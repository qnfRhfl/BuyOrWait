"""
살까말까 - 게임 하나의 할인 기록 만들기 (app.py 가 가져다 쓴다)

두 가지 출처가 있다.
  1) IsThereAnyDeal(ITAD) API: 한국 스팀 기준 몇 년치 가격 변동 기록. API 키가 있어야 한다.
     키는 이 폴더의 itad_key.txt 에 한 줄로 적거나, 환경 변수 ITAD_API_KEY 로 넣는다.
     받아 온 기록은 itad_cache.db 에 하루 동안 저장해서, 같은 게임을 다시 열면 바로 보인다.
  2) 우리가 모은 기록: salkka.db 의 price_history (update_prices.py 를 돌릴 때마다 쌓인다).
     ITAD 키가 없거나, ITAD 에 그 게임 기록이 없거나, 연결이 안 될 때 쓴다.

ITAD 이용약관에 따라 화면에 출처(IsThereAnyDeal)를 표시한다.
"""
import os
import sqlite3
import threading
from datetime import datetime, timedelta, timezone

import requests

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
KEY_FILE = os.path.join(BASE_DIR, "itad_key.txt")
CACHE_PATH = os.path.join(BASE_DIR, "itad_cache.db")   # salkka.db 와 따로 둬야 게임 목록을 다시 읽지 않는다

ITAD_API = "https://api.isthereanydeal.com"
STEAM_SHOP_ID = 61                  # ITAD 에서 스팀 상점 번호
COUNTRY = "KR"                      # 한국 스토어(원화) 기준
SINCE = "2010-01-01T00:00:00Z"      # 이때부터의 기록을 달라고 한다 (안 적으면 최근 3개월만 준다)
CACHE_HOURS = 24                    # 받아 온 기록을 이 시간 동안 다시 쓰기
TIMEOUT = 10                        # ITAD 응답을 기다리는 최대 시간(초)

KST = timezone(timedelta(hours=9))
_lock = threading.Lock()


def itad_key():
    key = os.environ.get("ITAD_API_KEY", "").strip()
    if not key and os.path.exists(KEY_FILE):
        # utf-8-sig: 메모장이 파일 앞에 붙이는 보이지 않는 표시(BOM)를 떼고 읽는다
        with open(KEY_FILE, encoding="utf-8-sig") as f:
            key = "".join(f.read().split())        # 줄바꿈, 띄어쓰기도 모두 뺀다
    return key or None


def now_kst():
    return datetime.now(KST).replace(microsecond=0)


def to_kst_iso(ts):
    """ITAD 시각(예: 2024-03-15T19:00:00+01:00)을 한국 시각 문자열로"""
    return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(KST).isoformat(timespec="seconds")


# ── ITAD 기록 저장소 ─────────────────────────────────
def cache_conn():
    conn = sqlite3.connect(CACHE_PATH, timeout=30)
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS itad_fetch (
        appid      INTEGER PRIMARY KEY,
        itad_id    TEXT,
        status     TEXT,      -- ok: 기록 있음, not_found: ITAD 에 없는 게임
        fetched_at TEXT
    );
    CREATE TABLE IF NOT EXISTS itad_history (
        appid   INTEGER,
        ts      TEXT,         -- 이 가격이 시작된 시각 (한국 시각)
        price   INTEGER,      -- 판매가 (원)
        regular INTEGER,      -- 정가 (원)
        cut     INTEGER,      -- 할인율 (%)
        PRIMARY KEY (appid, ts)
    );
    """)
    return conn


def fetch_itad(appid, key):
    """ITAD 에서 받아 온다. (상태, [(시각, 판매가, 정가, 할인율), ...], ITAD 게임 ID)"""
    s = requests.Session()
    s.headers["ITAD-API-Key"] = key        # 키를 주소에 넣지 않고 헤더로 보낸다
    r = s.get(f"{ITAD_API}/games/lookup/v1", params={"appid": appid}, timeout=TIMEOUT)
    r.raise_for_status()
    found = r.json()
    if not found.get("found"):
        return "not_found", [], None

    itad_id = found["game"]["id"]
    r = s.get(f"{ITAD_API}/games/history/v2", params={
        "id": itad_id, "country": COUNTRY, "shops": STEAM_SHOP_ID, "since": SINCE,
    }, timeout=TIMEOUT)
    r.raise_for_status()
    rows = []
    for item in r.json():
        deal = item.get("deal")
        if not deal:                       # 그 시점에 판매하지 않음
            continue
        rows.append((to_kst_iso(item["timestamp"]),
                     round(deal["price"]["amount"]), round(deal["regular"]["amount"]), int(deal["cut"])))
    rows.sort()
    return ("ok" if rows else "not_found"), rows, itad_id


def itad_history(appid):
    """(기록 목록 또는 None, 못 쓴 이유). 이유: no_key, not_found, error"""
    key = itad_key()
    if not key:
        return None, "no_key"
    with _lock:
        conn = cache_conn()
        try:
            row = conn.execute("SELECT status, fetched_at FROM itad_fetch WHERE appid = ?", (appid,)).fetchone()
            fresh = row and datetime.fromisoformat(row[1]) > now_kst() - timedelta(hours=CACHE_HOURS)
            if not fresh:
                try:
                    status, rows, itad_id = fetch_itad(appid, key)
                except (requests.RequestException, ValueError, KeyError) as e:
                    resp = getattr(e, "response", None)
                    code = resp.status_code if resp is not None else None
                    detail = resp.text[:200].replace("\n", " ") if resp is not None else ""
                    print(f"[ITAD] {appid} 가격 기록을 받지 못함: {type(e).__name__} {code or ''} {detail or e}")
                    if code in (401, 403):
                        print("[ITAD] 키가 거절됐어요. itad_key.txt 에 앱 페이지의 'API Key' 를 넣었는지 확인하세요.")
                        return None, "bad_key"
                    if not row:
                        return None, "error"
                    # 예전에 받아 둔 기록이 있으면 그걸 쓴다
                else:
                    conn.execute("DELETE FROM itad_history WHERE appid = ?", (appid,))
                    conn.executemany("INSERT OR REPLACE INTO itad_history VALUES (?,?,?,?,?)",
                                     [(appid, *x) for x in rows])
                    conn.execute("INSERT OR REPLACE INTO itad_fetch VALUES (?,?,?,?)",
                                 (appid, itad_id, status, now_kst().isoformat()))
                    conn.commit()
                    row = (status, None)
            if row[0] != "ok":
                return None, "not_found"
            rows = conn.execute("SELECT ts, price, regular, cut FROM itad_history WHERE appid = ? ORDER BY ts",
                                (appid,)).fetchall()
            return rows, None
        finally:
            conn.close()


# ── 우리가 모은 기록 ─────────────────────────────────
def local_history(db_path, appid):
    conn = sqlite3.connect(db_path, timeout=30)
    rows = conn.execute("""SELECT fetched_at, final_price, initial_price, discount FROM price_history
                           WHERE appid = ? ORDER BY fetched_at""", (appid,)).fetchall()
    conn.close()
    return rows


# ── 화면에 보낼 모양으로 정리 ────────────────────────
def summarize(rows):
    """rows: [(시각, 판매가, 정가, 할인율)] 를 시각 순서대로. 최저가, 최대 할인, 할인 횟수를 센다."""
    low = min(rows, key=lambda r: (r[1], r[0]))           # 가장 싼 가격, 같으면 가장 이른 때
    top = max(rows, key=lambda r: (r[3], r[0]))           # 가장 큰 할인율, 같으면 가장 최근
    sales, prev_cut = 0, 0
    for r in rows:
        if r[3] > 0 and prev_cut == 0:
            sales += 1
        prev_cut = r[3]
    return {
        "low": {"t": low[0], "price": low[1], "cut": low[3]},
        "max_cut": {"t": top[0], "price": top[1], "cut": top[3]},
        "sales": sales,
    }


NOTES = {
    None: "한국 스팀 스토어의 가격이 바뀐 기록이에요. 각 계단은 그 가격이 유지된 기간이에요.",
    "no_key": "우리가 가격을 확인한 날의 기록이에요. 확인한 날 사이에 있었던 할인은 빠져 있을 수 있어요. "
              "ITAD API 키를 넣으면 몇 년치 기록을 볼 수 있어요.",
    "not_found": "IsThereAnyDeal에 이 게임의 한국 스팀 기록이 없어서, 우리가 가격을 확인한 날의 기록을 보여줘요.",
    "error": "IsThereAnyDeal에 연결하지 못해서, 우리가 가격을 확인한 날의 기록을 보여줘요.",
    "bad_key": "IsThereAnyDeal이 API 키를 받아들이지 않아서, 우리가 가격을 확인한 날의 기록을 보여줘요. "
               "itad_key.txt 에 앱 페이지의 'API Key' 를 넣었는지 확인하세요.",
}


def build_history(db_path, appid):
    rows, why = itad_history(appid)
    source = "itad" if rows else "local"
    if not rows:
        rows = local_history(db_path, appid)
    if not rows:
        return None
    points = [{"t": t, "price": p, "regular": reg, "cut": cut} for t, p, reg, cut in rows]
    return {
        "appid": appid,
        "source": source,
        "kind": "change" if source == "itad" else "check",   # 점이 '가격이 바뀐 때'인지 '확인한 때'인지
        "note": NOTES[why if source == "local" else None],
        "until": now_kst().isoformat(),
        "points": points,
        "stats": summarize(rows),
    }
