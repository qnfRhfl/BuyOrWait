"""
살까말까 - 게임마다 한국 스팀의 역대 최저가를 IsThereAnyDeal(ITAD)에서 받아 salkka.db 에 저장한다.
app.py 는 이 값으로 '지금 구매'를 판단한다 (지금 가격이 역대 최저가와 거의 같으면 지금 구매).

  python crawl/update_lows.py           처음엔 10~15분(11만 개), 그다음부터 5~7분
  python crawl/update_lows.py --check   몇 개만 받아서 보여 주고 저장하지 않음 (키와 연결 확인용)

  1) 스팀 번호 → ITAD 번호   POST /lookup/id/shop/61/v1                  "app/번호" 를 200개씩
     한 번 찾은 번호는 저장해 두고, 새 게임과 못 찾은 지 7일 지난 게임만 다시 찾는다
  2) 역대 최저가             POST /games/storelow/v2?country=KR&shops=61  ITAD 번호를 200개씩

ITAD 키는 할인 기록 차트와 같은 itad_key.txt (또는 환경 변수 ITAD_API_KEY) 를 쓴다.
ITAD 요청 한도는 5분에 1,000번이라 0.4초 간격으로 보낸다. 중간에 멈춰도 받은 만큼은 저장돼 있다.
"""
import sys
import time
from datetime import datetime, timedelta

import requests

import collect_games as cg

sys.path.insert(0, cg.PROJECT_DIR)          # 프로젝트 폴더의 price_history.py 와 키 읽는 방법을 같이 쓴다
from price_history import COUNTRY, ITAD_API, STEAM_SHOP_ID, itad_key, to_kst_iso   # noqa: E402

BATCH = 200            # 한 번에 보내는 게임 수 (ITAD 가 한 번에 받는 최대)
PAUSE = 0.4            # 요청 사이에 쉬는 시간(초). 5분에 750번 정도라 한도(1,000번) 안쪽
RELOOK_DAYS = 7        # ITAD 에서 못 찾은 게임은 이 날짜가 지나면 다시 찾는다 (갓 나온 게임은 아직 없을 수 있음)
TIMEOUT = 30
RETRY_WAITS = (5, 15, 60, 120)          # 서버 오류나 연결 끊김 때 기다렸다 다시 보내는 시간(초)
CHECK_APPS = [264710, 553850, 1158310, 413150, 1086940]   # --check 로 볼 게임 (서브노티카, 헬다이버즈 2 ...)


class KeyRejected(Exception):
    """ITAD 가 키를 거절함 (401/403)"""


class BadRequest(Exception):
    """ITAD 가 요청 내용을 거절함 (400). 보낸 게임 수가 너무 많거나, 이상한 번호가 섞였을 때"""


def session(key):
    s = requests.Session()
    s.headers["ITAD-API-Key"] = key          # 키를 주소에 넣지 않고 헤더로 보낸다 (로그에 안 남게)
    return s


def post(s, path, body, params=None):
    """ITAD 에 POST 하고 JSON 을 돌려준다.
    429(요청이 너무 많음)는 알려 준 시간만큼, 서버 오류·연결 끊김은 RETRY_WAITS 만큼 쉬었다가 다시 보낸다."""
    tries = 0
    while True:
        try:
            r = s.post(ITAD_API + path, params=params, json=body, timeout=TIMEOUT)
        except requests.RequestException as e:
            problem = type(e).__name__
        else:
            if r.status_code in (401, 403):
                raise KeyRejected(r.text[:200])
            if r.status_code == 400:
                raise BadRequest(r.text[:200])
            if r.status_code == 429:
                wait = int(r.headers.get("Retry-After") or 60)
                print(f"  ITAD 가 요청이 많다고 해서 {wait}초 쉬어요")
                time.sleep(wait)
                continue                     # 한도를 지키면 풀리는 거라 실패로 세지 않는다
            if r.ok:
                time.sleep(PAUSE)
                return r.json()
            problem = f"HTTP {r.status_code}"
        if tries >= len(RETRY_WAITS):
            raise RuntimeError(f"ITAD {path} 요청이 계속 실패했어요 ({problem})")
        print(f"  ITAD 응답 문제({problem}), {RETRY_WAITS[tries]}초 뒤에 다시 보내요")
        time.sleep(RETRY_WAITS[tries])
        tries += 1


def post_split(s, path, items, params=None):
    """items 를 한 번에 보내고, 400 이 오면 반으로 나눠 다시 보낸다.
    (한 번에 받는 수가 생각보다 적거나, 거절당하는 번호가 섞였을 때 그것만 빼고 받으려고)
    받은 결과를 (dict 끼리는 합치고, list 끼리는 이어서) 하나로 돌려준다."""
    try:
        return post(s, path, items, params)
    except BadRequest as e:
        if len(items) == 1:
            print(f"  ITAD 가 {items[0]} 를 거절해서 건너뛰어요: {e}")
            return None
        half = len(items) // 2
        a = post_split(s, path, items[:half], params)
        b = post_split(s, path, items[half:], params)
        if isinstance(a, dict) or isinstance(b, dict):
            return {**(a or {}), **(b or {})}
        return (a or []) + (b or [])


def lookup(s, appids):
    """스팀 번호 → ITAD 게임 번호. {appid: '018d…' 또는 None(ITAD 에 없음)}"""
    data = post_split(s, f"/lookup/id/shop/{STEAM_SHOP_ID}/v1", [f"app/{a}" for a in appids])
    data = data if isinstance(data, dict) else {}
    return {a: data.get(f"app/{a}") or None for a in appids}


def parse_low(low):
    """storelow 의 낮은 가격 하나 → (판매가, 정가, 할인율, 한국 시각). 원화라 소수점 없이 반올림"""
    return (round(low["price"]["amount"]), round(low["regular"]["amount"]),
            int(low["cut"]), to_kst_iso(low["timestamp"]))


def storelow(s, gids):
    """ITAD 번호 → 한국 스팀 역대 최저가. {gid: (판매가, 정가, 할인율, 한국 시각)}. 기록이 없는 게임은 빠진다"""
    data = post_split(s, "/games/storelow/v2", list(gids), {"country": COUNTRY, "shops": STEAM_SHOP_ID})
    out = {}
    for item in data if isinstance(data, list) else []:
        steam = [x for x in item.get("lows") or [] if (x.get("shop") or {}).get("id") == STEAM_SHOP_ID]
        if not steam:
            continue
        try:
            out[item["id"]] = parse_low(steam[0])
        except (KeyError, TypeError, ValueError) as e:
            print(f"  {item.get('id')} 의 역대 최저가를 읽지 못했어요: {type(e).__name__} {e}")
    return out


def init_table(conn):
    conn.execute("""
    CREATE TABLE IF NOT EXISTS itad_low (
        appid      INTEGER PRIMARY KEY,
        itad_id    TEXT,      -- ITAD 게임 번호. NULL 이면 ITAD 에서 못 찾은 게임
        looked_at  TEXT,      -- ITAD 번호를 찾아본 때
        price      INTEGER,   -- 한국 스팀 역대 최저 판매가 (원). NULL 이면 ITAD 에 한국 스팀 기록이 없음
        regular    INTEGER,   -- 그때의 정가 (원)
        cut        INTEGER,   -- 그때의 할인율 (%)
        low_at     TEXT,      -- 그 가격이 나온 때 (한국 시각)
        fetched_at TEXT       -- 역대 최저가를 받은 때
    )""")
    conn.commit()


class Progress:
    def __init__(self, total, label):
        self.total, self.label, self.t0, self.last = total, label, time.time(), 0

    def show(self, done, force=False):
        if not force and time.time() - self.last < 20:
            return
        self.last = time.time()
        rate = done / max(time.time() - self.t0, 1e-6)
        left = (self.total - done) / rate / 60 if rate else 0
        print(f"  {self.label} {done:,}/{self.total:,} (남은 시간 약 {left:.0f}분)")


def find_ids(conn, s):
    relook = (datetime.now() - timedelta(days=RELOOK_DAYS)).isoformat(timespec="seconds")
    todo = [r[0] for r in conn.execute("""
        SELECT g.appid FROM games g LEFT JOIN itad_low l ON l.appid = g.appid
        WHERE l.appid IS NULL OR (l.itad_id IS NULL AND l.looked_at < ?)
        ORDER BY g.appid""", (relook,))]
    print(f"1) ITAD 번호 찾기: {len(todo):,}개 ({-(-len(todo) // BATCH):,}번 요청)")
    found, bar = 0, Progress(len(todo), "번호 찾기")
    for i in range(0, len(todo), BATCH):
        part = todo[i:i + BATCH]
        ids = lookup(s, part)
        t = cg.now()
        conn.executemany("""
            INSERT INTO itad_low (appid, itad_id, looked_at) VALUES (?, ?, ?)
            ON CONFLICT(appid) DO UPDATE SET itad_id = excluded.itad_id, looked_at = excluded.looked_at""",
            [(a, ids[a], t) for a in part])
        conn.commit()
        found += sum(1 for a in part if ids[a])
        bar.show(i + len(part))
    if todo:
        print(f"   찾음 {found:,}개, ITAD 에 없음 {len(todo) - found:,}개")


def fetch_lows(conn, s):
    by_gid = {}
    for appid, gid in conn.execute("SELECT appid, itad_id FROM itad_low WHERE itad_id IS NOT NULL ORDER BY appid"):
        by_gid.setdefault(gid, []).append(appid)       # 스팀 번호 두 개가 같은 ITAD 게임일 수도 있다
    gids = list(by_gid)
    print(f"2) 한국 스팀 역대 최저가 받기: ITAD 게임 {len(gids):,}개 ({-(-len(gids) // BATCH):,}번 요청)")
    have, bar = 0, Progress(len(gids), "역대 최저가")
    for i in range(0, len(gids), BATCH):
        part = gids[i:i + BATCH]
        lows = storelow(s, part)
        t = cg.now()
        rows = []
        for gid in part:
            low = lows.get(gid) or (None, None, None, None)   # 기록이 없으면 비워 둔다 (판단은 예전 기준으로)
            rows += [(*low, t, appid) for appid in by_gid[gid]]
        conn.executemany("UPDATE itad_low SET price = ?, regular = ?, cut = ?, low_at = ?, fetched_at = ? "
                         "WHERE appid = ?", rows)
        conn.commit()
        have += sum(len(by_gid[g]) for g in part if g in lows)
        bar.show(i + len(part))
    return have


def check(s):
    """키와 연결 확인: 몇 개만 받아서 보여 주고 DB 에는 저장하지 않는다"""
    names = {}
    try:
        conn = cg.connect()
        names = dict(conn.execute(f"SELECT appid, name FROM games WHERE appid IN ({','.join('?' * len(CHECK_APPS))})",
                                  CHECK_APPS).fetchall())
        conn.close()
    except Exception:          # DB 가 없어도 확인은 할 수 있다
        pass
    print("ITAD 연결 확인 (저장하지 않아요)")
    ids = lookup(s, CHECK_APPS)
    lows = storelow(s, [g for g in ids.values() if g])
    for a in CHECK_APPS:
        name = names.get(a, f"app/{a}")
        low = lows.get(ids[a])
        if not ids[a]:
            print(f"  {name}: ITAD 에 없음")
        elif not low:
            print(f"  {name}: 한국 스팀 기록 없음")
        else:
            price, regular, cut, at = low
            print(f"  {name}: 역대 최저 {price:,}원 (정가 {regular:,}원에서 {cut}% 할인, {at[:10]})")
    print("숫자가 보이면 키와 연결 모두 괜찮아요. 이제 옵션 없이 돌리면 전체를 받아요.")


def main():
    key = itad_key()
    if not key:
        print("ITAD API 키가 없어요. 프로젝트 폴더의 itad_key.txt 에 키를 한 줄로 넣어 주세요.")
        sys.exit(1)
    s = session(key)
    try:
        if "--check" in sys.argv:
            check(s)
            return
        conn = cg.connect()
        init_table(conn)
        t0 = time.time()
        find_ids(conn, s)
        have = fetch_lows(conn, s)
    except KeyRejected:
        print("ITAD 가 키를 거절했어요. itad_key.txt 에 ITAD 앱 페이지의 'API Key' 를 넣었는지 확인해 주세요.")
        sys.exit(1)

    total = conn.execute("SELECT COUNT(*) FROM games").fetchone()[0]
    print(f"\n── 역대 최저가 받기 끝 ({(time.time() - t0) / 60:.1f}분) ──")
    print(f"게임 {total:,}개 중 한국 스팀 역대 최저가가 있는 게임 {have:,}개")
    print("app.py 를 켜 둔 상태면 브라우저만 새로고침하면 새 판단이 보여요.")
    conn.close()


if __name__ == "__main__":
    main()
