"""
살까말까 - 부정 리뷰 본문 모으기 (한국어, 영어). '왜 한국에서만 평가가 낮을까?' 분석에 쓴다.

  python crawl/update_review_texts.py           한국어 평가 수치가 있는 게임(1,400개 정도)마다 1시간 안팎
  python crawl/update_review_texts.py --check   한 게임만 받아서 보여 주고 저장하지 않음

게임마다 최근 부정 리뷰를 한국어 200개, 영어 100개까지 받는다 (한국어 리뷰가 짧아서 더 받는다).
같은 게임에서 한국어 부정 리뷰가 영어보다 특히 많이 말하는 불만이 '한국에서만 평가가 낮은 이유'의 후보가 된다.
('도움이 됨' 순은 스팀이 최근 기간의 일부만 돌려줘서, 철권 7 처럼 부정 리뷰가 6천 개 넘는 게임도 6개만 왔다)

- 스팀 상점 페이지가 리뷰를 불러올 때 쓰는 /ajaxappreviews/{appid} 를 쓴다.
  (예전 /appreviews 주소는 2026년 10월 말부터 스팀 홈으로 넘어가서 못 쓴다)
- 저품질 리뷰와 '주제와 관계없는 리뷰 폭탄' 기간은 스팀 상점과 같은 기준으로 뺀다.
- 본문은 salkka.db 가 아니라 review_texts.db 에 따로 둔다 (크고, 화면은 분류 결과만 쓰기 때문).
- 작성자 정보(스팀 ID, 닉네임, 하드웨어)는 저장하지 않는다.
- 7일 안에 같은 방식으로 받은 게임은 건너뛰어서, 중간에 멈춰도 다시 실행하면 이어서 한다.
  (받는 방식(MODE)이 바뀌면 예전 방식으로 받은 게임은 다시 받는다)
"""
import os
import sqlite3
import sys
import time
from datetime import datetime, timedelta

import collect_games as cg

TEXT_DB = os.path.join(cg.PROJECT_DIR, "review_texts.db")
REVIEWS = "https://store.steampowered.com/ajaxappreviews/{appid}"
LANGS = ("koreana", "english")
PER_PAGE = 100         # 한 번 요청에 받는 리뷰 수 (스팀이 주는 최대)
PAGES = {"koreana": 2, "english": 1}   # 언어마다 받을 페이지 수 (한국어 리뷰는 짧아서 두 배)
MODE = "recent-200-100"                # 받는 방식 이름. 바꾸면 모든 게임을 다시 받는다
PAUSE = 0.6            # 요청 사이 쉬는 시간(초)
RECHECK_DAYS = 7       # 이 날짜 안에 받은 게임은 건너뛴다
CHECK_APP = 553850     # --check 로 볼 게임 (헬다이버즈 2)
PARAMS = {             # 상점 페이지가 보내는 값과 같게 맞추고, 정렬만 최근 순(recent)
    "filter": "recent", "review_type": "negative", "purchase_type": "all",
    "num_per_page": PER_PAGE, "filter_offtopic_activity": 1, "use_review_quality": 1,
    "date_range_type": "all", "playtime_filter_min": 0, "playtime_filter_max": 0, "playtime_type": "all",
}


def text_conn():
    conn = sqlite3.connect(TEXT_DB, timeout=60)
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS review_text (
        recommendationid TEXT PRIMARY KEY,
        appid      INTEGER,
        language   TEXT,      -- koreana / english
        review     TEXT,
        votes_up   INTEGER,   -- '도움이 됨' 수
        playtime   INTEGER,   -- 리뷰를 쓸 때까지 플레이한 시간 (분)
        created    TEXT,      -- 쓴 때 (한국 시각)
        fetched_at TEXT
    );
    CREATE INDEX IF NOT EXISTS review_text_app ON review_text (appid, language);
    CREATE TABLE IF NOT EXISTS review_text_fetch (
        appid      INTEGER,
        language   TEXT,
        n          INTEGER,   -- 받은 부정 리뷰 수
        fetched_at TEXT,
        PRIMARY KEY (appid, language)
    );
    """)
    if "mode" not in {r[1] for r in conn.execute("PRAGMA table_info(review_text_fetch)")}:
        conn.execute("ALTER TABLE review_text_fetch ADD COLUMN mode TEXT")   # 어떤 방식으로 받았는지
    return conn


def fetch(appid, lang):
    """최근 부정 리뷰 목록 [(번호, 본문, 도움이 됨, 플레이 시간, 쓴 때), ...]. 상점에 없는 게임이면 None.
    PAGES[lang] 페이지까지, 다음 페이지 표시(cursor)를 따라 넘긴다"""
    rows, seen, cursor = [], set(), "*"
    for _ in range(PAGES[lang]):
        data = cg.get_json(REVIEWS.format(appid=appid), {**PARAMS, "language": lang, "cursor": cursor})
        time.sleep(PAUSE)
        if not isinstance(data, dict) or data.get("success") != 1:
            return rows or None         # 없는 게임은 {"success": 42}
        page = data.get("reviews") or []
        for r in page:
            rid = str(r["recommendationid"])
            text = (r.get("review") or "").strip()
            if rid in seen or not text or r.get("voted_up"):
                continue
            seen.add(rid)
            created = datetime.fromtimestamp(int(r.get("timestamp_created") or 0)).isoformat(timespec="seconds")
            rows.append((rid, text, int(r.get("votes_up") or 0),
                         int((r.get("author") or {}).get("playtime_at_review") or 0), created))
        nxt = data.get("cursor")
        if len(page) < PER_PAGE or not nxt or nxt == cursor:
            break                       # 마지막 페이지
        cursor = nxt
    return rows


def targets(conn_main, conn_text):
    """한국어 평가 수치가 있는 게임 중, 7일 안에 두 언어 모두 받은 게임은 뺀다. 한국어 리뷰가 많은 순서로"""
    cutoff = (datetime.now() - timedelta(days=RECHECK_DAYS)).isoformat(timespec="seconds")
    done = {a for (a,) in conn_text.execute(
        "SELECT appid FROM review_text_fetch WHERE fetched_at >= ? AND mode = ? GROUP BY appid HAVING COUNT(*) = ?",
        (cutoff, MODE, len(LANGS)))}
    rows = conn_main.execute("""SELECT appid FROM review_summary WHERE language = 'koreana'
                                ORDER BY positive + negative DESC""").fetchall()
    return [a for (a,) in rows if a not in done]


def save(conn, appid, lang, rows):
    t = cg.now()
    conn.execute("DELETE FROM review_text WHERE appid = ? AND language = ?", (appid, lang))
    conn.executemany("INSERT OR REPLACE INTO review_text VALUES (?,?,?,?,?,?,?,?)",
                     [(rid, appid, lang, text, up, play, created, t) for rid, text, up, play, created in rows])
    conn.execute("INSERT OR REPLACE INTO review_text_fetch (appid, language, n, fetched_at, mode) VALUES (?,?,?,?,?)",
                 (appid, lang, len(rows), t, MODE))


def check():
    print(f"리뷰 받기 확인 (저장하지 않아요): app/{CHECK_APP}")
    for lang in LANGS:
        rows = fetch(CHECK_APP, lang)
        if rows is None:
            print(f"  {lang}: 받지 못했어요")
            continue
        print(f"  {lang}: 부정 리뷰 {len(rows)}개")
        for _, text, up, _, created in rows[:2]:
            print(f"    [도움이 됨 {up}, {created[:10]}] {' '.join(text.split())[:70]}")
    print("리뷰가 보이면 괜찮아요. 옵션 없이 돌리면 전체를 받아요.")


def main():
    if "--check" in sys.argv:
        check()
        return
    conn_main = cg.connect()
    conn = text_conn()
    todo = targets(conn_main, conn)
    conn_main.close()
    print(f"부정 리뷰 받기: 게임 {len(todo):,}개, 한국어 최대 {PAGES['koreana'] * PER_PAGE}개, 영어 최대 {PAGES['english'] * PER_PAGE}개씩 "
          f"(약 {len(todo) * 2.4 * (PAUSE + 0.4) / 60:.0f}분, 멈춰도 다시 실행하면 이어서 해요)")
    t0, got = time.time(), 0
    for i, appid in enumerate(todo, 1):
        for lang in LANGS:
            rows = fetch(appid, lang)
            save(conn, appid, lang, rows or [])
            got += len(rows or [])
        conn.commit()
        if i % 50 == 0 or i == len(todo):
            left = (time.time() - t0) / i * (len(todo) - i) / 60
            print(f"  {i:,}/{len(todo):,} 게임, 리뷰 {got:,}개 (남은 시간 약 {left:.0f}분)")
    total = conn.execute("SELECT language, COUNT(*) FROM review_text GROUP BY language").fetchall()
    conn.close()
    print("\n── 부정 리뷰 받기 끝 ──")
    print("저장된 리뷰: " + ", ".join(f"{lang} {n:,}개" for lang, n in total))
    print("이제 python crawl/review_topics.py 로 불만 종류를 나눠요.")


if __name__ == "__main__":
    main()
