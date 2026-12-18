"""
※ 지금은 직접 실행하지 않는 파일이다.
   crawl_store.py, update_prices.py, update_reviews.py 가 이 파일의 코드(상세 정보·리뷰 받기, DB 저장)를
   가져다 쓴다. 직접 실행하면 어떤 스크립트를 쓰면 되는지 안내만 보여준다.
   아래 설명은 10월에 SteamSpy 로 처음 모을 때의 방식이고, 꼭 필요하면 --steamspy 를 붙여 실행한다.

살까말까 - 유료 게임 대량 수집 스크립트 (build_db.py 를 대신함)

1단계: SteamSpy 전체 목록(보유자 많은 순, 페이지당 1,000개)에서 후보를 모은다.
2단계: 리뷰가 충분한 유료 게임만 골라, 리뷰 많은 순으로
       스팀 상세 정보(원화 가격, 장르, 한국어 지원) + 한국어/영어 리뷰 집계를 수집한다.

- 메타크리틱 점수는 있으면 저장하고, 없어도 제외하지 않는다.
- 무료 게임, DLC, 가격을 구할 수 없는 게임은 빼고 skipped 테이블에 이유를 남긴다.
- 게임 하나 끝날 때마다 저장하므로, 중간에 꺼도(Ctrl+C) 다시 실행하면 이어서 수집한다.
- build_db.py 로 만든 salkka.db 가 있으면 그대로 이어서 쓴다 (테이블 구조 같음).

실행:
  pip install requests
  python crawl/collect_games.py --check   후보 목록만 받고, 리뷰 기준별로 몇 개가 모일지 확인
  python crawl/collect_games.py           본 수집
  (PyCharm 에서는 파일을 열고 실행 버튼을 눌러도 된다)
"""
import json
import os
import re
import sqlite3
import sys
import time
from datetime import datetime

import requests

# ── 설정 ─────────────────────────────────────────────
# salkka.db 는 프로젝트 맨 위 폴더(app.py 옆)에 둔다.
# 이 파일이 crawl 폴더 안에 있으면 한 단계 위 폴더를, 아니면 같은 폴더를 쓴다.
# (PyCharm 에서 어느 폴더 기준으로 실행해도 같은 DB 를 찾도록 절대 경로로 만든다)
_HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT_DIR = os.path.dirname(_HERE) if os.path.basename(_HERE) == "crawl" else _HERE
DB_PATH = os.path.join(PROJECT_DIR, "salkka.db")
CANDIDATE_PAGES = 20    # SteamSpy 후보 페이지 수 (1페이지 = 1,000개, 페이지 사이 60초 대기)
MIN_REVIEWS = 200       # 전체 리뷰가 이보다 적은 게임은 제외 (--check 결과 보고 정하기)
TARGET_GAMES = 20500  # DB에 저장된 게임이 이 개수가 되면 수집을 멈춤 (None이면 끝까지)
MAX_GAMES = None        # 처음 시험할 때는 50 처럼 숫자를 넣고, 본 수집 때 None

SLEEP = 1.5             # 게임 상세 요청 후 대기(초). 스팀 요청 제한이 가장 빡빡한 곳
REVIEW_SLEEP = 0.5      # 상점 페이지(리뷰) 요청 후 대기(초). 요청 제한 메시지가 자주 나오면 1.5로

STEAMSPY = "https://steamspy.com/api.php"
APPDETAILS = "https://store.steampowered.com/api/appdetails"
# 2026년 10월 말부터 스팀이 /appreviews 주소를 막아서(홈으로 넘어감) 게임 상점 페이지의 리뷰 요약을 읽는다
APPPAGE = "https://store.steampowered.com/app/{appid}/"
STORE_HOME = "https://store.steampowered.com"
# 상점 페이지 아래쪽 리뷰 막대그래프에 쓰는 월별 추천·비추천 수. 모든 언어를 센다.
# 한국어와 영어 리뷰가 모두 많은 게임은 두 상점 페이지가 그 언어의 점수만 보여 주고 전체 언어 줄이 없어서,
# 이 수를 모두 더해 전체 언어 리뷰로 쓴다. 막대그래프 수는 상점 페이지의 전체 언어 수보다 10% 안팎 많게
# 나오기도 해서(예: S.T.A.L.K.E.R. 38,111개와 42,717개, 긍정률은 둘 다 94%) 상점 페이지 값이 있으면 그걸 먼저 쓴다
HISTOGRAM = "https://store.steampowered.com/appreviewhistogram/{appid}"
HISTOGRAM_PARAMS = {"l": "english", "review_score_preference": 0}
BACKOFF = [30, 60, 120, 300, 300]   # 실패할 때마다 기다리는 시간(초)

session = requests.Session()
session.headers["User-Agent"] = "Mozilla/5.0 (salkka capstone)"
# 성인 게임의 나이 확인 화면을 건너뛰기 위한 쿠키
for k, v in {"birthtime": "568022401", "lastagecheckage": "1-0-1988",
             "wants_mature_content": "1", "mature_content": "1"}.items():
    session.cookies.set(k, v, domain="store.steampowered.com")


class EndpointChanged(Exception):
    """스팀이 주소를 막거나 바꿔서, 몇 번을 다시 시도해도 소용없는 경우"""


def now():
    return datetime.now().isoformat(timespec="seconds")


def get_json(url, params):
    """요청이 막히거나(429, 빈 응답) 네트워크 오류가 나면 기다렸다가 다시 시도한다."""
    for attempt, wait in enumerate(BACKOFF, 1):
        try:
            r = session.get(url, params=params, timeout=30)
            if r.status_code in (400, 404):
                return None
            if r.status_code == 200 and r.history and "json" not in r.headers.get("content-type", ""):
                # JSON 대신 다른 페이지로 넘어감 → 기다려도 안 바뀌니 바로 알린다
                raise EndpointChanged(f"{url.split('?')[0]} 요청이 {r.url} 로 넘어가요")
            if r.status_code == 200 and r.text.strip() not in ("", "null"):
                return r.json()
            reason = f"HTTP {r.status_code}" if r.status_code != 200 else "빈 응답(요청 제한)"
        except (requests.RequestException, ValueError) as e:
            reason = type(e).__name__
        print(f"    {reason} → {wait}초 쉬었다가 다시 시도 ({attempt}/{len(BACKOFF)})")
        time.sleep(wait)
    raise RuntimeError(f"{url} 요청이 계속 실패했어요")


def get_page(url, params):
    """HTML 페이지를 받는다. 페이지가 없어서 스팀 홈으로 넘어가면 None."""
    for attempt, wait in enumerate(BACKOFF, 1):
        try:
            r = session.get(url, params=params, timeout=30)
            if r.status_code in (400, 404):
                return None
            if r.status_code == 200:
                if r.url.split("?")[0].rstrip("/") == STORE_HOME:
                    return None
                return r.text
            reason = f"HTTP {r.status_code}"
        except requests.RequestException as e:
            reason = type(e).__name__
        print(f"    {reason} → {wait}초 쉬었다가 다시 시도 ({attempt}/{len(BACKOFF)})")
        time.sleep(wait)
    raise RuntimeError(f"{url} 요청이 계속 실패했어요")


# 상점 페이지 리뷰 요약(마우스를 올리면 나오는 설명)에서 숫자를 읽는 패턴
# "사용자의 언어로 작성된 평가" = 페이지 언어(한국어/영어)로 쓴 리뷰만, "이 게임에 대한" = 전체 언어
# 그 언어 리뷰가 많아서 언어별 점수가 있는 페이지에는 언어 줄만 있고 전체 언어 줄은 없다.
# (예: 서브노티카는 한국어 페이지에 한국어 줄, 영어 페이지에 영어 줄만 있음 → 막대그래프로 센다)
# "지난 30일" 은 어느 페이지든 모든 언어를 센 같은 수다
REVIEW_PATTERNS = {
    "koreana": {
        "lang":   (re.compile(r"사용자의 언어로 작성된 평가 ([\d,]+)개 중 (\d+)%"), "total_first"),
        "all":    (re.compile(r"이 게임에 대한 사용자 평가 ([\d,]+)개 중 (\d+)%"), "total_first"),
        "recent": (re.compile(r"지난 30일 동안의 사용자 평가 ([\d,]+)개 중 (\d+)%"), "total_first"),
    },
    "english": {
        "lang":   (re.compile(r"(\d+)% of the ([\d,]+) user reviews in your language"), "rate_first"),
        "all":    (re.compile(r"(\d+)% of the ([\d,]+) user reviews for this game"), "rate_first"),
        "recent": (re.compile(r"(\d+)% of the ([\d,]+) user reviews in the last 30 days"), "rate_first"),
    },
}
TOOLTIP = re.compile(r'data-tooltip-html="([^"]*)"')


def parse_review_summary(html, lang):
    """상점 페이지에서 {"lang": (긍정, 부정), "all": ..., "recent": ...} 를 읽는다. 없는 항목은 빠진다.
    리뷰가 많지 않은 게임(대략 전체 2,000개 미만)은 스팀이 언어별 줄을 안 보여줘서 "lang" 이 없다."""
    tips = " | ".join(TOOLTIP.findall(html or ""))
    out = {}
    for key, (pat, order) in REVIEW_PATTERNS[lang].items():
        m = pat.search(tips)
        if not m:
            continue
        a, b = m.group(1).replace(",", ""), m.group(2).replace(",", "")
        total, rate = (int(a), int(b)) if order == "total_first" else (int(b), int(a))
        pos = round(total * rate / 100)
        out[key] = (pos, total - pos)
    return out


def parse_histogram(data):
    """리뷰 막대그래프 데이터(HISTOGRAM)의 월별 추천·비추천 수를 모두 더해 전체 언어 (긍정, 부정) 을 돌려준다.
    data 는 받은 JSON 글자든 읽은 dict 든 된다. 못 읽거나 리뷰가 없으면 None."""
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except ValueError:
            return None
    results = data.get("results") if isinstance(data, dict) else None
    rollups = results.get("rollups") if isinstance(results, dict) else None
    if not isinstance(rollups, list):
        return None
    up = sum(int(x.get("recommendations_up") or 0) for x in rollups if isinstance(x, dict))
    down = sum(int(x.get("recommendations_down") or 0) for x in rollups if isinstance(x, dict))
    return (up, down) if up + down > 0 else None


def fetch_histogram(appid):
    """막대그래프로 센 전체 언어 리뷰 {"all": (긍정, 부정)}. 못 받으면 {} 를 돌려주고 수집은 계속한다."""
    try:
        data = get_json(HISTOGRAM.format(appid=appid), HISTOGRAM_PARAMS)
    except (EndpointChanged, RuntimeError) as e:
        print(f"    리뷰 막대그래프를 못 받았어요 ({appid}): {e}")
        return {}
    finally:
        time.sleep(REVIEW_SLEEP)
    total = parse_histogram(data)
    return {"all": total} if total else {}


def parse_price(d):
    """(정가, 판매가, 할인율, 가격 출처) 를 돌려준다. 가격을 못 구하면 None.

    1순위: price_overview (게임 단품 가격)
    2순위: package_groups (단품 대신 패키지로만 파는 게임, 가장 싼 구매 옵션)
    스팀은 원화 가격을 100배 값으로 준다 (6480000 → 64,800원)
    """
    p = d.get("price_overview")
    if p and p.get("initial", 0) > 0:
        return p["initial"] // 100, p["final"] // 100, p.get("discount_percent", 0), "app"

    best = None
    for group in d.get("package_groups", []):
        for sub in group.get("subs", []):
            final = sub.get("price_in_cents_with_discount", 0) // 100
            if final <= 0:
                continue
            pct = sub.get("percent_savings")
            if not isinstance(pct, int):
                m = re.search(r"(\d+)%", sub.get("percent_savings_text", ""))
                pct = int(m.group(1)) if m else 0
            initial = int(round(final / (1 - pct / 100), -2)) if 0 < pct < 100 else final
            if best is None or final < best[1]:
                best = (initial, final, pct, "package")
    return best


def init_db(conn):
    conn.executescript("""
    -- 서비스가 쓰는 테이블 (build_db.py 와 같은 구조)
    CREATE TABLE IF NOT EXISTS games (
        appid          INTEGER PRIMARY KEY,
        name           TEXT NOT NULL,
        metacritic     INTEGER,          -- 없으면 NULL
        korean_support INTEGER,          -- 1: 한국어 지원, 0: 미지원
        release_date   TEXT,
        header_image   TEXT,
        updated_at     TEXT
    );
    CREATE TABLE IF NOT EXISTS price_history (
        appid          INTEGER NOT NULL REFERENCES games(appid),
        initial_price  INTEGER NOT NULL, -- 정가 (원)
        final_price    INTEGER NOT NULL, -- 판매가 (원)
        discount       INTEGER NOT NULL, -- 할인율 (%)
        price_source   TEXT,             -- app: 단품 가격, package: 패키지 가격
        fetched_at     TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_price_appid ON price_history (appid, fetched_at);
    CREATE TABLE IF NOT EXISTS review_summary (
        appid          INTEGER NOT NULL REFERENCES games(appid),
        language       TEXT NOT NULL,    -- koreana, english
        positive       INTEGER NOT NULL,
        negative       INTEGER NOT NULL,
        fetched_at     TEXT NOT NULL,
        PRIMARY KEY (appid, language)
    );

    -- 장르: 한 게임이 여러 장르를 가지므로 연결 테이블로 저장
    CREATE TABLE IF NOT EXISTS genres (
        id             INTEGER PRIMARY KEY,
        name           TEXT NOT NULL     -- 액션, RPG, 인디 ...
    );
    CREATE TABLE IF NOT EXISTS game_genres (
        appid          INTEGER NOT NULL REFERENCES games(appid),
        genre_id       INTEGER NOT NULL REFERENCES genres(id),
        PRIMARY KEY (appid, genre_id)
    );
    CREATE INDEX IF NOT EXISTS idx_game_genres_genre ON game_genres (genre_id);

    -- 수집용 테이블 (서비스 화면에서는 안 씀)
    CREATE TABLE IF NOT EXISTS candidates (
        appid INTEGER PRIMARY KEY, name TEXT,
        positive INTEGER, negative INTEGER, owners TEXT, initialprice_usd INTEGER
    );
    CREATE TABLE IF NOT EXISTS fetched_pages (page INTEGER PRIMARY KEY);
    CREATE TABLE IF NOT EXISTS skipped (appid INTEGER PRIMARY KEY, reason TEXT, fetched_at TEXT);
    """)


# ── 1단계: 후보 목록 ─────────────────────────────────
def fetch_candidates(conn):
    done = {r[0] for r in conn.execute("SELECT page FROM fetched_pages")}
    first = True
    for page in range(CANDIDATE_PAGES):
        if page in done:
            continue
        if not first:
            print("  SteamSpy 요청 제한 때문에 60초 기다리는 중...")
            time.sleep(61)
        first = False

        print(f"후보 목록 {page + 1}/{CANDIDATE_PAGES}페이지 가져오는 중...")
        data = get_json(STEAMSPY, {"request": "all", "page": page}) or {}
        rows = [
            (int(v["appid"]), v.get("name"), int(v.get("positive") or 0),
             int(v.get("negative") or 0), v.get("owners"), int(v.get("initialprice") or 0))
            for v in data.values()
        ]
        if not rows:
            print("  SteamSpy 목록이 여기서 끝났어요.")
            break
        conn.executemany("INSERT OR IGNORE INTO candidates VALUES (?,?,?,?,?,?)", rows)
        conn.execute("INSERT OR IGNORE INTO fetched_pages VALUES (?)", (page,))
        conn.commit()
        print(f"  {len(rows):,}개 받음")


# ── 2단계: 게임별 상세 수집 ──────────────────────────
def skip(conn, appid, reason):
    conn.execute("INSERT OR REPLACE INTO skipped VALUES (?,?,?)", (appid, reason, now()))
    return f"제외: {reason}"


def fetch_game(appid):
    """스팀에서 게임 하나의 정보를 모두 받아온다. DB는 건드리지 않는다.
    제외할 게임이면 {"skip": 사유}, 아니면 저장할 값을 담은 dict 를 돌려준다."""
    data = get_json(APPDETAILS, {"appids": appid, "cc": "kr", "l": "korean"})
    time.sleep(SLEEP)
    item = (data or {}).get(str(appid)) or {}
    if not item.get("success"):
        return {"appid": appid, "skip": "스토어 정보 없음"}

    d = item["data"]
    if d.get("type") != "game":
        return {"appid": appid, "skip": "게임 아님"}
    if d.get("is_free"):
        return {"appid": appid, "skip": "무료 게임"}
    price = parse_price(d)
    if price is None:
        return {"appid": appid, "skip": "가격 없음"}

    # 한국어 페이지 → 한국어 리뷰 + 전체 + 최근 30일, 영어 페이지 → 영어 리뷰
    reviews = {}
    for lang in ["koreana", "english"]:
        html = get_page(APPPAGE.format(appid=appid), {"l": lang, "cc": "kr"})
        time.sleep(REVIEW_SLEEP)
        if html is None:
            return {"appid": appid, "skip": "한국 상점 페이지 없음"}
        found = parse_review_summary(html, lang)
        if "lang" in found:
            reviews[lang] = found["lang"]
        for key in ("all", "recent"):
            if key in found and key not in reviews:
                reviews[key] = found[key]
    if "all" not in reviews and ("koreana" in reviews or "english" in reviews):
        # 두 페이지 모두 언어별 점수만 보여 준 큰 게임: 전체 언어는 막대그래프로 센다
        reviews.update(fetch_histogram(appid))

    langs = d.get("supported_languages", "")
    return {
        "appid": appid,
        "name": d.get("name"),
        "metacritic": (d.get("metacritic") or {}).get("score"),
        "korean": int("한국어" in langs or "Korean" in langs),
        "release_date": (d.get("release_date") or {}).get("date", ""),
        "header_image": d.get("header_image", ""),
        "genres": [(int(g["id"]), g["description"]) for g in d.get("genres", [])],
        "price": price,
        "reviews": reviews,
    }


def save_game(conn, g):
    """fetch_game 결과를 DB에 쓴다. 스팀 요청이 다 끝난 뒤라 DB를 잠그는 시간이 아주 짧다."""
    appid = g["appid"]
    if "skip" in g:
        return skip(conn, appid, g["skip"])

    t = now()
    conn.execute("""INSERT OR REPLACE INTO games
                    (appid, name, metacritic, korean_support, release_date, header_image, updated_at)
                    VALUES (?,?,?,?,?,?,?)""",
                 (appid, g["name"], g["metacritic"], g["korean"], g["release_date"], g["header_image"], t))
    for gid, gname in g["genres"]:
        conn.execute("INSERT OR IGNORE INTO genres (id, name) VALUES (?,?)", (gid, gname))
        conn.execute("INSERT OR IGNORE INTO game_genres (appid, genre_id) VALUES (?,?)", (appid, gid))

    initial, final, discount, source = g["price"]
    conn.execute("""INSERT INTO price_history
                    (appid, initial_price, final_price, discount, price_source, fetched_at)
                    VALUES (?,?,?,?,?,?)""",
                 (appid, initial, final, discount, source, t))

    reviews = dict(g["reviews"])
    if "all" not in reviews:
        # 상점 페이지에도 막대그래프에도 전체 언어 수가 없으면 검색 목록에서 읽은 값으로 채움
        reviews.update(all_reviews_from_lists(conn, appid))

    # 이번에 못 읽은 언어의 예전 값이 남지 않도록 지우고 새로 쓴다
    conn.execute("DELETE FROM review_summary WHERE appid = ?", (appid,))
    for lang, (pos, neg) in reviews.items():
        conn.execute("""INSERT INTO review_summary
                        (appid, language, positive, negative, fetched_at) VALUES (?,?,?,?,?)""",
                     (appid, lang, pos, neg, t))

    line = (f"{(g['name'] or '')[:26]:<26} | {'한글' if g['korean'] else '한글X':<3} | "
            f"{final:>7,}원 | {', '.join(n for _, n in g['genres'][:2])}")
    for lang, label in [("koreana", "ko"), ("english", "en"), ("all", "전체")]:
        if lang in reviews:
            pos, neg = reviews[lang]
            total = pos + neg
            line += f" | {label} {pos / total * 100:.0f}% ({total:,})" if total else f" | {label} 0"
        elif lang != "all":
            line += f" | {label} 표본 부족"
    return line


def all_reviews_from_lists(conn, appid):
    """crawl_store.py 의 store_list 나 SteamSpy candidates 에 있는 전체 리뷰 수를 찾는다.
    store_list 에서 english_only = 1 인 줄은 영어 리뷰만 센 값이라 쓰지 않는다.
    (그 칸이 없는 예전 DB 면 첫 쿼리가 실패해서 candidates 로 넘어간다)"""
    queries = [
        "SELECT total_reviews, review_rate FROM store_list WHERE appid = ? AND NOT COALESCE(english_only, 0)",
        "SELECT positive + negative, positive * 100.0 / (positive + negative) FROM candidates "
        "WHERE appid = ? AND positive + negative > 0",
    ]
    for q in queries:
        try:
            row = conn.execute(q, (appid,)).fetchone()
        except sqlite3.OperationalError:     # 그 테이블이 아직 없음
            continue
        if row and row[0] and row[1] is not None:
            pos = round(row[0] * row[1] / 100)
            return {"all": (pos, row[0] - pos)}
    return {}


def stale_review_appids(conn):
    """리뷰 요약을 새 방식(전체 리뷰 줄 포함)으로 받지 못한 게임 = 다시 받아야 하는 게임

    스팀 검색 목록(store_list)에서 리뷰가 0개로 나온 게임은 뺀다.
    리뷰가 없으니 다시 받아도 전체 리뷰 줄이 생기지 않고, 그러면 실행할 때마다
    같은 게임 수만 개를 다시 받느라 이틀 넘게 걸린다. 나중에 리뷰가 생기면
    목록을 새로 긁을 때(--relist) 0보다 커져서 다시 대상이 된다."""
    has_list = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'store_list'").fetchone()
    no_reviews = ("AND g.appid NOT IN (SELECT appid FROM store_list WHERE total_reviews = 0)"
                  if has_list else "")
    return [r[0] for r in conn.execute(f"""
        SELECT g.appid FROM games g
        WHERE g.appid NOT IN (SELECT appid FROM review_summary WHERE language IN ('all', 'recent'))
          AND g.appid NOT IN (SELECT appid FROM skipped)
          {no_reviews}
        ORDER BY g.updated_at
    """)]


LOCK_HELP = """
salkka.db 를 다른 프로그램이 계속 쓰고 있어서 저장하지 못했어요. 아래를 확인하고 다시 실행하세요.
  1. collect_games.py / crawl_store.py 가 다른 창(PyCharm 실행 탭, 터미널)에서 같이 돌고 있지 않은지
  2. PyCharm 데이터베이스 창이나 DB Browser 에서 salkka.db 를 열어 두고 저장(commit)하지 않은 변경이 없는지
  3. salkka.db-journal 파일은 직접 지우지 마세요. 다른 프로그램을 다 닫고 다시 실행하면 저절로 정리돼요.
지금까지 모은 게임은 저장돼 있고, 다시 실행하면 이어서 수집해요."""


def connect():
    """DB 연결. 다른 프로그램이 잠깐 DB를 쓰고 있으면 최대 60초까지 기다린다."""
    conn = sqlite3.connect(DB_PATH, timeout=60)
    try:
        # WAL 모드: 수집 중에도 app.py 나 DB 뷰어가 DB를 읽을 수 있고, 서로 덜 막는다
        conn.execute("PRAGMA journal_mode=WAL")
    except sqlite3.OperationalError:
        pass   # 다른 프로그램이 열고 있으면 이번엔 못 바꿔도 괜찮음
    return conn


def check_counts(conn):
    """리뷰 기준을 바꿨을 때 유료 게임이 몇 개 남는지 보여준다 (스팀 요청 없음)"""
    pages = conn.execute("SELECT COUNT(*) FROM fetched_pages").fetchone()[0]
    n_cand = conn.execute("SELECT COUNT(*) FROM candidates").fetchone()[0]
    n_paid = conn.execute("SELECT COUNT(*) FROM candidates WHERE initialprice_usd > 0").fetchone()[0]
    print(f"\n받은 페이지 {pages}개, 후보 {n_cand:,}개 (그중 유료 {n_paid:,}개)")
    if n_cand < pages * 900:
        print("  ※ 후보 수가 페이지 수에 비해 적어요. 페이지 번호가 겹쳤을 수 있으니 페이지를 1~2개 더 늘려 보세요.")
    print("\n리뷰 기준별 수집 대상 (유료 게임, DLC 등은 수집 중 추가로 빠져서 실제로는 5~15% 줄어요)")
    best = None
    for th in [50, 100, 200, 300, 500, 1000]:
        n = conn.execute("""SELECT COUNT(*) FROM candidates
                            WHERE initialprice_usd > 0 AND positive + negative >= ?""", (th,)).fetchone()[0]
        hours = n * (SLEEP + REVIEW_SLEEP * 2 + 1) / 3600
        mark = "  ← 지금 설정" if th == MIN_REVIEWS else ""
        print(f"  리뷰 {th:>5,}개 이상: {n:>7,}개  (약 {hours:.1f}시간){mark}")
        if TARGET_GAMES and n * 0.85 >= TARGET_GAMES:
            best = th   # 목표를 넘기는 기준 중 가장 높은 것

    if TARGET_GAMES:
        print(f"\n목표 {TARGET_GAMES:,}개 기준:")
        if best:
            print(f"  → MIN_REVIEWS = {best} 로 두면 목표를 넘길 수 있어요.")
        else:
            print(f"  → 아직 부족해요. CANDIDATE_PAGES 를 {pages + 10} 정도로 올리고 --check 를 다시 실행하세요."
                  " (이미 받은 페이지는 건너뛰어요)")


def main():
    conn = connect()
    init_db(conn)

    fetch_candidates(conn)

    if "--check" in sys.argv:
        check_counts(conn)
        conn.close()
        return

    targets = [r[0] for r in conn.execute("""
        SELECT appid FROM candidates
        WHERE initialprice_usd > 0 AND positive + negative >= ?
          AND appid NOT IN (SELECT appid FROM games)
          AND appid NOT IN (SELECT appid FROM skipped)
        ORDER BY positive + negative DESC
    """, (MIN_REVIEWS,))]
    if MAX_GAMES:
        targets = targets[:MAX_GAMES]

    n_cand = conn.execute("SELECT COUNT(*) FROM candidates").fetchone()[0]
    print(f"\n후보 {n_cand:,}개")
    fix_stale_reviews(conn)
    collect_targets(conn, targets, TARGET_GAMES)
    print_summary(conn)
    conn.close()


def fix_stale_reviews(conn):
    """이미 저장했지만 리뷰를 제대로 못 받은 게임을 먼저 다시 받는다 (목표 개수에 영향 없음)."""
    stale = stale_review_appids(conn)
    if stale:
        print(f"리뷰를 다시 받아야 하는 기존 게임 {len(stale):,}개부터 고칠게요.")
        collect_targets(conn, stale, None)
        print()


def collect_targets(conn, targets, target_games=None):
    """목록의 게임을 차례로 수집한다. crawl_store.py 에서도 같이 쓴다."""
    n_done = conn.execute("SELECT COUNT(*) FROM games").fetchone()[0]
    eta_h = len(targets) * (SLEEP + REVIEW_SLEEP * 2 + 1) / 3600
    print(f"이미 저장된 게임 {n_done:,}개, 이번에 수집할 게임 {len(targets):,}개")
    print(f"예상 시간 약 {eta_h:.1f}시간 (Ctrl+C로 멈추면 다음 실행 때 이어서 해요)\n")

    start = time.time()
    try:
        for i, appid in enumerate(targets, 1):
            if target_games and conn.execute("SELECT COUNT(*) FROM games").fetchone()[0] >= target_games:
                print(f"\n목표 {target_games:,}개를 채워서 멈췄어요.")
                break
            try:
                result = fetch_game(appid)
            except EndpointChanged as e:
                print(f"\n스팀 쪽 주소가 바뀌어서 수집을 멈췄어요: {e}")
                print("다시 시도해도 똑같으니, 이 메시지를 그대로 보여주면 코드를 고칠게요.")
                return
            except RuntimeError as e:
                print(f"[{i:,}/{len(targets):,}] 실패: {e} (다음 실행 때 다시 시도)")
                continue

            for attempt in range(1, 4):
                try:
                    msg = save_game(conn, result)
                    conn.commit()
                    break
                except sqlite3.OperationalError as e:
                    conn.rollback()
                    if "locked" not in str(e) and "busy" not in str(e):
                        raise
                    print(f"    DB가 다른 프로그램에 잠겨 있어요 → 30초 뒤 다시 저장 ({attempt}/3)")
                    time.sleep(30)
            else:
                print(LOCK_HELP)
                return
            left = (time.time() - start) / i * (len(targets) - i) / 60
            print(f"[{i:,}/{len(targets):,} 남은 {left:.0f}분] {msg}")
    except KeyboardInterrupt:
        conn.commit()
        print("\n중단했어요. 다시 실행하면 이어서 수집해요.")


def print_summary(conn):
    print("\n── 수집 결과 ──")
    print(f"게임 {conn.execute('SELECT COUNT(*) FROM games').fetchone()[0]:,}개")
    for name, cnt in conn.execute("""
        SELECT g.name, COUNT(*) FROM game_genres gg JOIN genres g ON g.id = gg.genre_id
        GROUP BY g.id ORDER BY COUNT(*) DESC LIMIT 12
    """):
        print(f"  {name}: {cnt:,}개")
    for reason, cnt in conn.execute("SELECT reason, COUNT(*) FROM skipped GROUP BY reason ORDER BY 2 DESC"):
        print(f"  제외 - {reason}: {cnt:,}개")


USAGE = """
이 파일은 다른 수집 스크립트가 같이 쓰는 코드라서, 직접 실행해도 새 게임을 모으지 않아요.
(10월에 SteamSpy로 받아 둔 옛날 후보 목록만 보기 때문에 항상 '수집할 게임 0개'가 나와요)

이렇게 실행하세요.
  새로 나온 게임 추가 (1~2분 + 새 게임 수만큼)
    python crawl/crawl_store.py --new
  검색 목록 전체를 다시 긁어서 빠진 게임까지 추가 (약 1시간 + 새 게임 수만큼)
    python crawl/crawl_store.py --relist
  모든 게임의 가격 새로고침 (약 40분)
    python crawl/update_prices.py
  리뷰 새로고침 (4~5시간)
    python crawl/update_reviews.py
"""

if __name__ == "__main__":
    if "--steamspy" in sys.argv:
        main()          # 10월의 SteamSpy 방식 (보통은 쓸 일 없음)
    else:
        print(USAGE)
