"""
살까말까 - 리뷰 수치 빠르게 새로고침

리뷰만 다시 받는다 (가격은 update_prices.py, 새 게임은 crawl_store.py).
게임마다 모든 페이지를 받던 예전 방식 대신, 필요한 것만 골라 받아서 훨씬 빠르다.

1단계 (모든 게임, 약 1시간)
  스팀 검색 목록은 한 번에 100개씩 리뷰 수와 긍정률을 준다.
  이걸로 DB 에 있는 게임의 전체 언어 리뷰를 새로 맞춘다.
  단, 리뷰가 많아서 스팀이 언어별 점수를 보여 주는 게임은 검색 목록 숫자가 영어 리뷰만 센 값이라
  (crawl_store.py 가 english_only = 1 로 표시) 여기서는 쓰지 않고 2단계에서 받는다.
2단계 (리뷰가 많은 게임만, 1만 2천 개 정도, 3~4시간)
  한국어·영어 리뷰 수는 게임 상점 페이지에만 나오고, 스팀은 리뷰가 많은 게임에만 언어별 수를 보여준다.
  그래서 전체 리뷰가 MIN_LANG_REVIEWS 이상인 게임만 한국어·영어 상점 페이지를 받아
  한국어, 영어, 최근 30일, 전체 언어 리뷰를 새로 맞춘다. 게임 정보(장르, 가격)는 다시 받지 않는다.
  전체 언어는 상점 페이지의 '이 게임에 대한 사용자 평가' 줄에서 읽고, 한국어·영어 페이지 모두
  그 언어 점수만 보여 주는 게임(한국어 리뷰도 많은 큰 게임, 1,400개 정도)은 리뷰 막대그래프 수를 더해서 센다.

- 중간에 꺼도(Ctrl+C) 다시 실행하면 이어서 한다. (RECHECK_HOURS 안에 받은 게임은 건너뜀)
- app.py 를 켜 둔 채로 실행해도 되고, 끝나면 화면을 새로고침하면 새 수치가 보인다.

실행:
  python crawl/update_reviews.py --check     몇 개를 받을지, 얼마나 걸릴지만 보기
  python crawl/update_reviews.py             1단계 + 2단계
  python crawl/update_reviews.py --skip-list 1단계(검색 목록)는 건너뛰고 2단계만
"""
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta

import requests

import collect_games as cg
import crawl_store as cs

# ── 설정 ─────────────────────────────────────────────
MIN_LANG_REVIEWS = 300   # 전체 리뷰가 이 이상인 게임만 한국어·영어 리뷰를 받는다
                         # (300 이상이면 한국어 수치가 있는 게임의 98%가 들어온다)
LIST_MAX_AGE_HOURS = 24  # 검색 목록이 이보다 오래됐으면 1단계에서 다시 긁는다
RECHECK_HOURS = 20       # 이 시간 안에 이미 받은 게임은 2단계에서 건너뛴다 (이어하기)
WORKERS = 3              # 동시에 받는 개수
RATE = 2.0               # 초당 최대 요청 수 (모든 작업 합계). 요청 제한 메시지가 없으면 3까지 올려도 된다
BACKOFF = [30, 60, 120, 300, 300]


# ── 요청 속도 조절: 여러 작업이 같이 써도 초당 RATE 번을 넘지 않게 ──
class Limiter:
    def __init__(self, per_sec):
        self.gap = 1 / per_sec
        self.next = 0.0
        self.pause_until = 0.0
        self.lock = threading.Lock()

    def wait(self):
        with self.lock:
            t = max(time.monotonic(), self.next, self.pause_until)
            self.next = t + self.gap
        time.sleep(max(0.0, t - time.monotonic()))

    def pause(self, seconds):
        """요청 제한에 걸리면 모든 작업을 같이 쉬게 한다"""
        with self.lock:
            self.pause_until = max(self.pause_until, time.monotonic() + seconds)


limiter = Limiter(RATE)
_local = threading.local()


def session():
    """작업(스레드)마다 따로 쓰는 연결. 나이 확인 쿠키는 collect_games 것을 그대로 쓴다."""
    s = getattr(_local, "s", None)
    if s is None:
        s = requests.Session()
        s.headers.update(cg.session.headers)
        s.cookies.update(cg.session.cookies)
        _local.s = s
    return s


def get_page(url, params):
    """상점 페이지 HTML. 페이지가 없어서 스팀 홈으로 넘어가면 None."""
    for attempt, wait in enumerate(BACKOFF, 1):
        limiter.wait()
        try:
            r = session().get(url, params=params, timeout=30)
            if r.status_code in (400, 404):
                return None
            if r.status_code == 200:
                return None if r.url.split("?")[0].rstrip("/") == cg.STORE_HOME else r.text
            reason = f"HTTP {r.status_code}"
        except requests.RequestException as e:
            reason = type(e).__name__
        print(f"    {reason} → 모든 요청을 {wait}초 쉬었다가 다시 시도 ({attempt}/{len(BACKOFF)})")
        limiter.pause(wait)
    raise RuntimeError(f"{url} 요청이 계속 실패했어요")


def fetch_reviews(appid):
    """한국어 페이지 → 한국어, 최근 30일, 전체 언어 / 영어 페이지 → 영어 (+ 한국어 페이지에 없던 줄).
    두 페이지 모두 그 언어 점수만 보여 주면 전체 언어는 리뷰 막대그래프로 센다. 상점 페이지가 없으면 None."""
    rows = {}
    for lang, key in (("koreana", "koreana"), ("english", "english")):
        html = get_page(cg.APPPAGE.format(appid=appid), {"l": lang, "cc": "kr"})
        if html is None:
            return None
        found = cg.parse_review_summary(html, lang)
        if "lang" in found:
            rows[key] = found["lang"]
        for extra in ("all", "recent"):
            if extra in found and extra not in rows:
                rows[extra] = found[extra]
    if "all" not in rows and ("koreana" in rows or "english" in rows):
        try:
            total = cg.parse_histogram(get_page(cg.HISTOGRAM.format(appid=appid), cg.HISTOGRAM_PARAMS))
        except RuntimeError:
            total = None        # 막대그래프만 못 받은 거라 나머지 수치는 그대로 저장한다
        if total:
            rows["all"] = total
    return rows


# ── 1단계: 검색 목록으로 전체 언어 리뷰 맞추기 ──────────
def refresh_list(conn):
    # 전체 목록을 마지막으로 끝까지 긁은 때로 판단한다. listed_at 은 매일 도는 --new 가 맨 앞 몇 페이지만
    # 오늘 날짜로 바꿔서, 그 최댓값으로 보면 목록 전체가 늘 새것처럼 보인다
    last = cs.state(conn, "finished_at")
    old = not last or datetime.fromisoformat(last) < datetime.now() - timedelta(hours=LIST_MAX_AGE_HOURS)
    if old and cs.state(conn, "finished") == "1":
        when = f"{last[:10]}에 마지막으로 다 긁은" if last else "다 긁은 날짜 기록이 없는"
        print(f"{when} 검색 목록이라 새로 긁어요. (1시간 정도)")
        cs.set_state(conn, "next_start", 0)
        cs.set_state(conn, "finished", 0)
        conn.commit()
    cs.crawl_list(conn)          # 중간에 멈췄던 거면 이어서 긁는다

    # 검색 목록의 리뷰 수와 긍정률로 'all' 줄을 새로 쓴다.
    # 영어 리뷰만 센 줄(english_only = 1)은 전체 언어가 아니라서 건너뛰고 2단계가 채운다.
    # english_only 가 비어 있는 예전 줄은, 영어 리뷰 수치가 있는 게임(= 스팀이 언어별 점수를 보여 주는 게임)을 건너뛴다
    n = conn.execute("""
        INSERT OR REPLACE INTO review_summary (appid, language, positive, negative, fetched_at)
        SELECT s.appid, 'all',
               CAST(ROUND(s.total_reviews * s.review_rate / 100.0) AS INTEGER),
               s.total_reviews - CAST(ROUND(s.total_reviews * s.review_rate / 100.0) AS INTEGER),
               s.listed_at
        FROM store_list s JOIN games g ON g.appid = s.appid
        WHERE s.total_reviews > 0 AND s.review_rate IS NOT NULL
          AND (s.english_only = 0
               OR (s.english_only IS NULL
                   AND s.appid NOT IN (SELECT appid FROM review_summary WHERE language = 'english')))
    """).rowcount
    conn.commit()
    lang_only = conn.execute("SELECT COUNT(*) FROM store_list WHERE english_only = 1").fetchone()[0]
    print(f"전체 언어 리뷰를 {n:,}개 게임에 새로 맞췄어요."
          + (f" (검색 목록이 영어 리뷰만 보여 준 {lang_only:,}개는 2단계에서 받아요)" if lang_only else "") + "\n")


# ── 2단계: 리뷰가 많은 게임의 한국어·영어·최근 30일 ──────
def targets(conn):
    """2단계에서 받을 게임: 리뷰가 MIN_LANG_REVIEWS 이상이거나, 언어별 점수가 있는 게임.
    (언어별 점수가 있으면 전체 리뷰가 2,000개를 넘는데, 검색 목록의 영어 리뷰 수는 그보다 훨씬 적을 수 있다)
    검색 목록에 안 나오는 게임(소프트웨어로 분류된 Wallpaper Engine 등 70개 정도)도 영어 리뷰 수치가 있으면 넣는다"""
    conn.execute("CREATE TABLE IF NOT EXISTS review_checked (appid INTEGER PRIMARY KEY, checked_at TEXT)")
    cutoff = (datetime.now() - timedelta(hours=RECHECK_HOURS)).isoformat(timespec="seconds")
    return [r[0] for r in conn.execute("""
        SELECT g.appid FROM games g LEFT JOIN store_list s ON s.appid = g.appid
        WHERE (s.total_reviews >= ? OR s.english_only = 1
               OR g.appid IN (SELECT appid FROM review_summary WHERE language = 'english'))
          AND g.appid NOT IN (SELECT appid FROM review_checked WHERE checked_at >= ?)
        ORDER BY s.total_reviews DESC
    """, (MIN_LANG_REVIEWS, cutoff))]


def save(conn, appid, rows, t, stats):
    before = {lang: (p, n) for lang, p, n in conn.execute(
        "SELECT language, positive, negative FROM review_summary WHERE appid = ? AND language IN ('koreana','english','recent')",
        (appid,))}
    # 이번에 페이지에서 사라진 언어 줄은 지운다 (지금 스팀에 없는 수치).
    # 전체 언어('all')는 못 읽었을 때 예전 값이라도 남기려고 지우지 않고, 읽었으면 덮어쓴다
    conn.execute("DELETE FROM review_summary WHERE appid = ? AND language IN ('koreana','english','recent')", (appid,))
    for lang, (pos, neg) in rows.items():
        conn.execute("INSERT OR REPLACE INTO review_summary (appid, language, positive, negative, fetched_at) "
                     "VALUES (?,?,?,?,?)", (appid, lang, pos, neg, t))
    conn.execute("INSERT OR REPLACE INTO review_checked VALUES (?, ?)", (appid, t))
    if "koreana" in rows and "koreana" not in before:
        stats["ko_new"] += 1
    if "koreana" in before and "koreana" not in rows:
        stats["ko_gone"] += 1
    stats["done"] += 1


def refresh_languages(conn, todo):
    if not todo:
        print("2단계: 새로 받을 게임이 없어요. (최근에 이미 받았어요)")
        return
    hours = len(todo) * 2 / RATE / 3600
    print(f"2단계: 리뷰 {MIN_LANG_REVIEWS:,}개 이상인 게임 {len(todo):,}개의 한국어·영어 리뷰를 받아요. 약 {hours:.1f}시간 걸려요.")
    print("       (Ctrl+C 로 멈추면 다음 실행 때 이어서 해요)\n")
    stats = {"done": 0, "gone": 0, "fail": 0, "ko_new": 0, "ko_gone": 0}
    names = dict(conn.execute("SELECT appid, name FROM games"))
    start = time.time()
    pool = ThreadPoolExecutor(max_workers=WORKERS)
    try:
        # 한꺼번에 다 넣지 않고 조금씩 넣어서, 멈췄을 때 남은 작업이 쌓여 있지 않게 한다
        for i in range(0, len(todo), 200):
            futures = {pool.submit(fetch_reviews, a): a for a in todo[i:i + 200]}
            for f in as_completed(futures):
                appid = futures[f]
                try:
                    rows = f.result()
                except RuntimeError as e:
                    stats["fail"] += 1
                    print(f"  실패: {names.get(appid, appid)} ({e})")
                    continue
                t = cg.now()
                if rows is None:
                    stats["gone"] += 1
                    conn.execute("INSERT OR REPLACE INTO review_checked VALUES (?, ?)", (appid, t))
                else:
                    save(conn, appid, rows, t, stats)
            conn.commit()
            n = min(i + 200, len(todo))
            left = (time.time() - start) / n * (len(todo) - n) / 60
            print(f"[{n:,}/{len(todo):,} 남은 {left:.0f}분] 한국어 수치 새로 생김 {stats['ko_new']}, "
                  f"없어짐 {stats['ko_gone']}, 상점 페이지 없음 {stats['gone']}, 실패 {stats['fail']}")
    except KeyboardInterrupt:
        pool.shutdown(wait=False, cancel_futures=True)
        conn.commit()
        print("\n중단했어요. 여기까지 받은 리뷰는 저장됐고, 다시 실행하면 이어서 해요.")
        raise
    pool.shutdown()
    print(f"\n2단계 끝: {stats['done']:,}개 게임의 언어별 리뷰를 새로 받았어요.")


def english_as_all(conn):
    """'전체 언어' 줄이 영어 줄과 거의 같은 게임 수. 예전 1단계가 검색 목록의 영어 수치를 전체 언어로 쓴 흔적이라
    2단계가 돌면 줄어든다. (리뷰가 거의 영어뿐인 게임은 원래부터 비슷할 수 있어서 0이 되지는 않는다)"""
    return conn.execute("""
        SELECT COUNT(*) FROM review_summary a
        JOIN review_summary e ON e.appid = a.appid AND e.language = 'english'
        WHERE a.language = 'all'
          AND ABS((a.positive + a.negative) - (e.positive + e.negative)) <= MAX(5, (e.positive + e.negative) * 0.002)
    """).fetchone()[0]


def summary(conn):
    count = {lang: n for lang, n in conn.execute(
        "SELECT language, COUNT(*) FROM review_summary GROUP BY language")}
    print("\n── 리뷰 새로고침 결과 ──")
    print(f"한국어 리뷰 수치가 있는 게임 {count.get('koreana', 0):,}개, "
          f"영어 {count.get('english', 0):,}개, 최근 30일 {count.get('recent', 0):,}개")
    print(f"전체 언어 수가 영어 수와 거의 같은 게임 {english_as_all(conn):,}개 "
          "(수천 개면 예전 방식으로 영어 수치가 들어간 것이라 2단계를 끝까지 돌리면 줄어요)")
    rows = conn.execute("""
        SELECT g.name, a.positive * 100.0 / (a.positive + a.negative), r.positive * 100.0 / (r.positive + r.negative)
        FROM review_summary r JOIN review_summary a ON a.appid = r.appid AND a.language = 'all'
        JOIN games g ON g.appid = r.appid
        WHERE r.language = 'recent' AND r.positive + r.negative >= 100 AND a.positive + a.negative > 0
        ORDER BY (r.positive * 1.0 / (r.positive + r.negative)) - (a.positive * 1.0 / (a.positive + a.negative))
        LIMIT 5
    """).fetchall()
    if rows:
        print("최근 30일 반응이 가장 나빠진 게임:")
        for name, all_rate, recent_rate in rows:
            print(f"  {name[:30]}: 전체 {all_rate:.0f}% → 최근 {recent_rate:.0f}%")


def main():
    conn = cg.connect()
    cg.init_db(conn)
    cs.init_list_tables(conn)

    if "--check" in sys.argv:
        todo = targets(conn)
        total = conn.execute("SELECT COUNT(*) FROM games").fetchone()[0]
        last = cs.state(conn, "finished_at")
        print(f"DB 게임 {total:,}개")
        print(f"1단계: 전체 언어 리뷰 새로 맞추기 (검색 목록을 끝까지 긁은 때 {last[:16] if last else '기록 없음'}), 약 1시간")
        print(f"2단계: 리뷰 {MIN_LANG_REVIEWS:,}개 이상인 게임 중 받을 게임 {len(todo):,}개, 약 {len(todo) * 2 / RATE / 3600:.1f}시간")
        print(f"전체 언어 수가 영어 수와 거의 같은 게임 {english_as_all(conn):,}개 "
              "(수천 개면 예전 방식으로 영어 수치가 들어간 것이라, 2단계를 돌리면 고쳐져요)")
        print("  (예전처럼 모든 게임의 상점 페이지와 게임 정보를 받으면 "
              f"약 {total * (cg.SLEEP + cg.REVIEW_SLEEP * 2 + 1.5) / 3600:.0f}시간)")
        conn.close()
        return

    try:
        if "--skip-list" not in sys.argv:
            refresh_list(conn)
        refresh_languages(conn, targets(conn))
        summary(conn)
    except KeyboardInterrupt:
        pass
    except cg.EndpointChanged as e:
        print(f"\n스팀 쪽 주소가 바뀌어서 멈췄어요: {e}\n이 메시지를 그대로 보여주면 코드를 고칠게요.")
    finally:
        conn.commit()
        conn.close()


if __name__ == "__main__":
    main()
