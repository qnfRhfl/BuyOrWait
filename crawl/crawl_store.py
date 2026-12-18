"""
살까말까 - SteamSpy 없이 스팀 스토어 검색 목록을 직접 긁어서 수집하는 스크립트

1단계: 스팀 스토어 검색 결과(게임만, 부분 유료화 게임 숨김)를 처음부터 끝까지 넘기며
       appid, 전체 리뷰 수, 긍정률, 원화 가격, 할인율을 store_list 테이블에 저장한다.
       (100개씩, 전체 게임이 10만 개 남짓이면 약 1,000번 요청, 30~40분)
2단계: 리뷰가 충분한 유료 게임만 골라 리뷰 많은 순으로 상세 정보와 언어별 리뷰를 수집한다.
       이 부분은 collect_games.py 의 코드를 그대로 쓴다 (같은 폴더에 있어야 함).

- 1단계, 2단계 모두 중간에 꺼도(Ctrl+C) 다시 실행하면 이어서 한다.
- 결과는 collect_games.py 와 같은 salkka.db 에 저장되므로 app.py 를 고칠 필요가 없다.

실행:
  pip install requests beautifulsoup4
  python crawl/crawl_store.py --check    목록만 긁고, 리뷰 기준별로 몇 개가 모일지 확인
  python crawl/crawl_store.py            본 수집
  python crawl/crawl_store.py --relist   목록을 처음부터 다시 긁기 (가격·리뷰 수 새로고침)
  python crawl/crawl_store.py --new      최근에 나온 게임만 빠르게 추가 (목록은 1~2분)
  python crawl/crawl_store.py --adult    '성인' 표시에 쓰는 태그만 빠르게 채우기 (2분 안팎, 한 번만)

--new 는 검색 결과를 출시일 최신순으로 받아서, 목록에 없던 게임이 더 나오지 않는 페이지까지만 본다.
오늘 나온 게임은 보통 첫 페이지에 다 있다. 출시일이 예전인데 스팀에 늦게 올라온 게임은
못 볼 수 있으니, 가끔(한두 주에 한 번) --relist 로 전체를 다시 긁는다.

목록에는 게임마다 인기 사용자 태그(많이 붙은 순 7개 안팎)와 콘텐츠 설명 번호도 같이 저장한다.
app.py 는 이걸로 '성인' 표시를 붙인다. --adult 는 '헨타이', '선정적 콘텐츠' 태그 검색 결과만
긁어서, 목록을 다시 긁지 않고도 성인 표시에 필요한 게임의 태그를 채운다.

리뷰가 많은 게임은 검색 목록이 영어 리뷰만 센 점수를 보여 준다 (스팀의 언어별 점수, 설명에
"calculated from reviews written in your language" 가 붙음). 그런 줄은 english_only = 1 로 표시해서,
update_reviews.py 가 전체 언어 리뷰로 잘못 쓰지 않게 한다.
"""
import json
import re
import sqlite3
import sys
import time

from bs4 import BeautifulSoup

import collect_games as cg

# ── 설정 ─────────────────────────────────────────────
MIN_REVIEWS = 0       # 전체 리뷰가 이보다 적은 게임은 제외 (--check 결과 보고 정하기)
TARGET_GAMES = None     # DB에 저장된 게임이 이 개수가 되면 수집을 멈춤 (None이면 끝까지)
MAX_GAMES = None        # 처음 시험할 때는 50 처럼 숫자를 넣고, 본 수집 때 None
PAGE_SIZE = 100         # 검색 결과 한 번에 받는 개수
LIST_SLEEP = 1.5        # 검색 목록 요청 사이 대기(초)
NEW_MAX_PAGES = 30      # --new 로 볼 최신 출시 페이지 수의 최대 (30페이지 = 3,000개 ≈ 한 달 치)
ADULT_SEARCH_TAGS = {9130: "헨타이", 12095: "선정적 콘텐츠"}   # --adult 로 긁는 태그 검색 (스팀 태그 번호)

SEARCH = "https://store.steampowered.com/search/results/"
SEARCH_PARAMS = {
    "query": "",
    "category1": 998,       # 게임만 (DLC, 사운드트랙, 소프트웨어 제외)
    "hidef2p": 1,           # 부분 유료화(무료) 게임 숨김
    "sort_by": "Name_ASC",  # 이름순: 긁는 도중 순서가 잘 안 바뀜
    "infinite": 1,          # HTML 대신 JSON으로 받기
    "cc": "kr",             # 원화 가격
    "l": "english",         # 리뷰 문구를 영어로 받아야 숫자를 안정적으로 읽을 수 있음
}
REVIEW_EN = re.compile(r"(\d+)% of the ([\d,]+) user reviews")
REVIEW_KO = re.compile(r"([\d,]+)\s*개 중\s*(\d+)\s*%")
# 리뷰 설명에 이 말이 있으면 위 숫자는 영어 리뷰만 센 것이다 (스팀 언어별 점수)
LANG_ONLY = ("written in your language", "사용자의 언어")


def init_list_tables(conn):
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS store_list (
        appid          INTEGER PRIMARY KEY,
        name           TEXT,
        total_reviews  INTEGER,   -- 리뷰 수 (10개 미만이면 스팀이 안 보여줘서 0). english_only = 1 이면 영어 리뷰만 센 수
        review_rate    INTEGER,   -- 긍정률 (%). 위와 같은 리뷰로 센 값
        final_price    INTEGER,   -- 판매가 (원), 무료면 0, 가격 없으면 NULL
        discount       INTEGER,
        released       TEXT,
        listed_at      TEXT,
        tagids         TEXT,      -- 인기 사용자 태그 번호 (JSON, 많이 붙은 순)
        descids        TEXT,      -- 스팀 콘텐츠 설명 번호 (JSON, 1 일부 노출, 3·4 성인용 등)
        english_only   INTEGER    -- 1: 리뷰 수·긍정률이 영어 리뷰만 센 값, 0: 전체 언어, NULL: 이 칸이 생기기 전에 긁은 줄
    );
    CREATE TABLE IF NOT EXISTS crawl_state (key TEXT PRIMARY KEY, value TEXT);
    """)
    # 예전에 만든 목록 테이블에는 없는 칸을 더한다 (이미 있으면 그대로)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(store_list)")}
    for col, kind in (("tagids", "TEXT"), ("descids", "TEXT"), ("english_only", "INTEGER")):
        if col not in cols:
            conn.execute(f"ALTER TABLE store_list ADD COLUMN {col} {kind}")
    conn.commit()


# 목록 한 줄 저장. 칸 이름을 적어 둬야 테이블에 칸이 늘어도 순서가 안 꼬인다
UPSERT_LIST = """INSERT OR REPLACE INTO store_list
    (appid, name, total_reviews, review_rate, final_price, discount, released, listed_at, tagids, descids, english_only)
    VALUES (?,?,?,?,?,?,?,?,?,?,?)"""


def id_list(text):
    """'[16250,4085,9541]' 같은 속성 값을 숫자 목록 JSON 으로 정리한다."""
    return json.dumps([int(x) for x in re.findall(r"\d+", text or "")])


def state(conn, key, default=None):
    row = conn.execute("SELECT value FROM crawl_state WHERE key = ?", (key,)).fetchone()
    return row[0] if row else default


def set_state(conn, key, value):
    conn.execute("INSERT OR REPLACE INTO crawl_state VALUES (?, ?)", (key, str(value)))


def parse_rows(results_html):
    """검색 결과 HTML 에서 게임 줄을 읽는다. (읽은 전체 줄 수, 게임 목록) 을 돌려준다."""
    soup = BeautifulSoup(results_html, "html.parser")
    rows = soup.select("a.search_result_row")
    games = []
    for a in rows:
        ids = a.get("data-ds-appid", "")
        if not ids.isdigit():          # 번들·패키지는 appid 가 여러 개라 건너뜀
            continue

        title = a.select_one("span.title")
        tip_el = a.select_one(".search_review_summary")
        tip = tip_el.get("data-tooltip-html", "") if tip_el else ""
        total, rate = 0, None
        m = REVIEW_EN.search(tip)
        if m:
            rate, total = int(m.group(1)), int(m.group(2).replace(",", ""))
        else:
            m = REVIEW_KO.search(tip)
            if m:
                total, rate = int(m.group(1).replace(",", "")), int(m.group(2))

        price_el = a.select_one("[data-price-final]")
        final_price = int(price_el["data-price-final"]) // 100 if price_el else None
        disc_el = a.select_one("[data-discount]")
        if disc_el and disc_el["data-discount"].isdigit():
            discount = int(disc_el["data-discount"])
        else:
            pct = a.select_one(".discount_pct, .search_discount span")
            m = re.search(r"(\d+)%", pct.get_text()) if pct else None
            discount = int(m.group(1)) if m else 0

        released = a.select_one(".search_released")
        english_only = int(bool(total) and any(p in tip for p in LANG_ONLY))
        games.append((
            int(ids), title.get_text(strip=True) if title else "",
            total, rate, final_price, discount,
            released.get_text(strip=True) if released else "", cg.now(),
            id_list(a.get("data-ds-tagids")), id_list(a.get("data-ds-descids")),
            english_only,
        ))
    return len(rows), games


def crawl_list(conn):
    if "--relist" in sys.argv:
        set_state(conn, "next_start", 0)
        set_state(conn, "finished", 0)
        conn.commit()

    if state(conn, "finished") == "1":
        n = conn.execute("SELECT COUNT(*) FROM store_list").fetchone()[0]
        print(f"검색 목록은 이미 다 긁었어요 ({n:,}개). 새로 긁으려면 --relist 를 붙여 실행하세요.")
        return

    start = int(state(conn, "next_start", 0))
    total = int(state(conn, "total_count", 0)) or None
    began = time.time()
    first_start = start
    print(f"스팀 검색 목록 긁기 시작 ({start:,}번째부터)")
    try:
        while True:
            data = cg.get_json(SEARCH, {**SEARCH_PARAMS, "start": start, "count": PAGE_SIZE}) or {}
            total = data.get("total_count") or total
            n_rows, games = parse_rows(data.get("results_html", ""))
            if n_rows == 0:
                if total and start < total * 0.98:
                    print(f"  ※ 스팀이 {start:,}번째 이후 결과를 주지 않아요 (전체 {total:,}개). "
                          "여기까지 모은 목록으로 진행해요.")
                set_state(conn, "finished", 1)
                set_state(conn, "finished_at", cg.now())
                conn.commit()
                break

            conn.executemany(UPSERT_LIST, games)
            start += n_rows                     # 실제로 받은 줄 수만큼 넘김
            set_state(conn, "next_start", start)
            if total:
                set_state(conn, "total_count", total)
            conn.commit()

            done = start - first_start
            if total:
                left = (time.time() - began) / done * max(total - start, 0) / 60
                print(f"  {start:,}/{total:,} (이번 페이지 게임 {len(games)}개, 남은 {left:.0f}분)")
            else:
                print(f"  {start:,}개째 (이번 페이지 게임 {len(games)}개)")
            if total and start >= total:
                set_state(conn, "finished", 1)
                set_state(conn, "finished_at", cg.now())    # 전체 목록을 다 긁은 때 (update_reviews.py 가 봄)
                conn.commit()
                break
            time.sleep(LIST_SLEEP)
    except KeyboardInterrupt:
        conn.commit()
        print("\n목록 긁기를 멈췄어요. 다시 실행하면 이어서 해요.")
        raise


def crawl_new(conn):
    """출시일 최신순으로 앞쪽 페이지만 긁어서, 목록(store_list)에 없던 게임을 더한다.
    목록에 없던 게임이 하나도 없는 페이지가 나오면 거기서 멈춘다 (이미 아는 구간에 닿은 것)."""
    known = {r[0] for r in conn.execute("SELECT appid FROM store_list")}
    added = 0
    print("최근에 나온 게임 찾기 (출시일 최신순)")
    try:
        for page in range(NEW_MAX_PAGES):
            data = cg.get_json(SEARCH, {**SEARCH_PARAMS, "sort_by": "Released_DESC",
                                        "start": page * PAGE_SIZE, "count": PAGE_SIZE}) or {}
            n_rows, games = parse_rows(data.get("results_html", ""))
            if n_rows == 0:
                break
            # 이미 아는 게임도 다시 저장해서 가격·리뷰 수를 새것으로 바꾼다
            conn.executemany(UPSERT_LIST, games)
            conn.commit()
            new = [g for g in games if g[0] not in known]
            known.update(g[0] for g in new)
            added += len(new)
            newest, oldest = games[0][6] if games else "", games[-1][6] if games else ""
            print(f"  {page + 1}페이지 ({newest} ~ {oldest} 출시): 목록에 없던 게임 {len(new)}개")
            if not new:
                break
            time.sleep(LIST_SLEEP)
        else:
            print(f"  ※ {NEW_MAX_PAGES}페이지까지 새 게임이 계속 나와요. 오래 안 돌렸다면 --relist 로 전체를 긁어 주세요.")
    except KeyboardInterrupt:
        conn.commit()
        print("\n멈췄어요. 여기까지 찾은 게임은 목록에 저장됐어요.")
        raise
    print(f"목록에 새로 들어온 게임 {added:,}개")


def crawl_adult(conn):
    """'헨타이', '선정적 콘텐츠' 태그 검색 결과만 끝까지 긁어서 그 게임들의 태그를 채운다.
    성인 표시가 붙는 게임은 둘 중 하나의 태그가 꼭 있어서, 목록 전체(17만 개)를 다시 긁지 않아도 된다."""
    for tag, label in ADULT_SEARCH_TAGS.items():
        start, total = 0, None
        print(f"'{label}' 태그가 붙은 게임 찾기")
        try:
            while True:
                data = cg.get_json(SEARCH, {**SEARCH_PARAMS, "tags": tag,
                                            "start": start, "count": PAGE_SIZE}) or {}
                total = data.get("total_count") or total
                n_rows, games = parse_rows(data.get("results_html", ""))
                if n_rows == 0:
                    break
                conn.executemany(UPSERT_LIST, games)
                conn.commit()
                start += n_rows
                print(f"  {start:,}/{total:,}" if total else f"  {start:,}개째")
                if total and start >= total:
                    break
                time.sleep(LIST_SLEEP)
        except KeyboardInterrupt:
            conn.commit()
            print("\n멈췄어요. 여기까지 받은 태그는 저장됐고, 다시 실행하면 처음부터 다시 긁어요.")
            raise
    n = conn.execute("SELECT COUNT(*) FROM store_list WHERE tagids IS NOT NULL").fetchone()[0]
    print(f"태그 정보가 있는 게임 {n:,}개. app.py 를 다시 켜면(또는 화면을 새로고침하면) '성인' 표시가 보여요.")


def check_counts(conn):
    n_all = conn.execute("SELECT COUNT(*) FROM store_list").fetchone()[0]
    n_paid = conn.execute("SELECT COUNT(*) FROM store_list WHERE final_price > 0").fetchone()[0]
    print(f"\n목록 {n_all:,}개 (그중 가격이 있는 유료 게임 {n_paid:,}개)")
    print("\n리뷰 기준별 수집 대상 (DLC 등은 수집 중 추가로 빠져서 실제로는 조금 줄어요)")
    per_game = cg.SLEEP + cg.REVIEW_SLEEP * 2 + 1
    best = None
    for th in [50, 100, 200, 300, 500, 1000]:
        n = conn.execute("""SELECT COUNT(*) FROM store_list
                            WHERE final_price > 0 AND total_reviews >= ?""", (th,)).fetchone()[0]
        mark = "  ← 지금 설정" if th == MIN_REVIEWS else ""
        print(f"  리뷰 {th:>5,}개 이상: {n:>7,}개  (약 {n * per_game / 3600:.1f}시간){mark}")
        if TARGET_GAMES and n * 0.95 >= TARGET_GAMES:
            best = th
    if TARGET_GAMES:
        print(f"\n목표 {TARGET_GAMES:,}개 기준:")
        if best:
            print(f"  → MIN_REVIEWS = {best} 로 두면 목표를 넘길 수 있어요.")
        else:
            print("  → 리뷰 50개 기준으로도 부족해요. TARGET_GAMES 를 낮추거나 MIN_REVIEWS 를 더 낮춰 보세요.")


def main():
    conn = cg.connect()
    cg.init_db(conn)
    init_list_tables(conn)

    try:
        if "--new" in sys.argv:
            crawl_new(conn)          # 최근 출시분만 (1~2분)
        elif "--adult" in sys.argv:
            crawl_adult(conn)        # 성인 표시용 태그만 (2분 안팎)
        else:
            crawl_list(conn)         # 처음부터 끝까지, 또는 멈춘 데서 이어서
    except KeyboardInterrupt:
        conn.close()
        return
    except cg.EndpointChanged as e:
        print(f"\n스팀 검색 주소가 바뀌어서 멈췄어요: {e}\n이 메시지를 그대로 보여주면 코드를 고칠게요.")
        conn.close()
        return

    if "--check" in sys.argv:
        check_counts(conn)
        conn.close()
        return

    targets = [r[0] for r in conn.execute("""
        SELECT appid FROM store_list
        WHERE final_price > 0 AND total_reviews >= ?
          AND appid NOT IN (SELECT appid FROM games)
          AND appid NOT IN (SELECT appid FROM skipped)
        ORDER BY total_reviews DESC
    """, (MIN_REVIEWS,))]
    if MAX_GAMES:
        targets = targets[:MAX_GAMES]

    print()
    cg.fix_stale_reviews(conn)
    cg.collect_targets(conn, targets, TARGET_GAMES)
    cg.print_summary(conn)
    conn.close()


if __name__ == "__main__":
    main()
