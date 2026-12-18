"""
살까말까 - 자동 수집 (Windows 작업 스케줄러가 매일 실행한다)

매일           새 게임 추가(crawl_store.py --new) → 가격 새로고침(update_prices.py)
               → 역대 최저가 새로고침(update_lows.py, ITAD 키가 있을 때만, 5~7분)
수요일·일요일  + 리뷰 새로고침(update_reviews.py, 4~5시간)
토요일         + 부정 리뷰 새로고침(update_review_texts.py, 1시간 안팎: 받은 지 7일 지난 게임만)
               → 불만 종류 나누기(review_topics.py, 1분)

- 한 단계가 실패해도 다음 단계는 계속한다.
- 기록은 logs 폴더에 날짜별 파일(crawl_2026-12-16.log)로 남고, 한 줄 요약은 logs/summary.txt 에 쌓인다.
  30일 지난 기록 파일은 지운다.
- 지난번 자동 수집이 아직 돌고 있으면(예: 리뷰 새로고침이 안 끝났으면) 새로 시작하지 않는다.

등록: crawl/register_task.ps1 (한 번만)
직접 실행:
  python crawl/daily.py             오늘 할 일을 바로 실행
  python crawl/daily.py --plan      무엇을 할지만 보여주고 끝냄
  python crawl/daily.py --reviews   요일과 상관없이 리뷰 새로고침까지
  python crawl/daily.py --texts     요일과 상관없이 부정 리뷰 새로고침과 불만 종류 나누기까지
"""
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.dirname(HERE)
LOG_DIR = os.path.join(PROJECT, "logs")
LOCK_PATH = os.path.join(LOG_DIR, "daily.lock")

REVIEW_WEEKDAYS = {2, 6}    # 리뷰까지 새로고침하는 요일 (0=월, 1=화, 2=수, 3=목, 4=금, 5=토, 6=일)
TEXT_WEEKDAYS = {5}         # 부정 리뷰 본문을 다시 받고 불만 종류를 다시 나누는 요일 (리뷰 새로고침이 없는 토요일)
KEEP_LOG_DAYS = 30          # 이보다 오래된 기록 파일은 지운다
LOCK_STALE_HOURS = 12       # 잠금 파일이 이보다 오래됐으면 지난 실행이 비정상으로 끝난 것으로 보고 무시
WEEKDAY_KO = "월화수목금토일"


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def has_itad_key():
    """ITAD 키가 있는지만 본다 (내용은 update_lows.py 가 읽는다)"""
    path = os.path.join(PROJECT, "itad_key.txt")
    return bool(os.environ.get("ITAD_API_KEY", "").strip()) or (os.path.exists(path) and os.path.getsize(path) > 0)


def todays_steps(today, force_reviews=False, force_texts=False):
    steps = [("새 게임 추가", ["crawl_store.py", "--new"]),
             ("가격 새로고침", ["update_prices.py"])]
    if has_itad_key():                              # 키가 없으면 매일 실패로 남지 않게 빼 둔다
        steps.append(("역대 최저가 새로고침", ["update_lows.py"]))
    if force_reviews or today.weekday() in REVIEW_WEEKDAYS:
        steps.append(("리뷰 새로고침", ["update_reviews.py"]))
    if force_texts or today.weekday() in TEXT_WEEKDAYS:
        steps.append(("부정 리뷰 새로고침", ["update_review_texts.py"]))
        steps.append(("불만 종류 나누기", ["review_topics.py"]))
    return steps


def take_lock():
    """다른 자동 수집이 돌고 있으면 False. 잠금 파일은 끝날 때 지운다."""
    if os.path.exists(LOCK_PATH):
        age_h = (time.time() - os.path.getmtime(LOCK_PATH)) / 3600
        if age_h < LOCK_STALE_HOURS:
            return False
        os.remove(LOCK_PATH)                      # 비정상 종료로 남은 잠금
    try:
        with open(LOCK_PATH, "x", encoding="utf-8") as f:
            f.write(f"{os.getpid()} {now()}\n")
    except FileExistsError:                       # 거의 같은 순간에 다른 실행이 잡음
        return False
    return True


def release_lock():
    try:
        os.remove(LOCK_PATH)
    except OSError:
        pass


def clean_old_logs():
    limit = time.time() - KEEP_LOG_DAYS * 86400
    for name in os.listdir(LOG_DIR):
        path = os.path.join(LOG_DIR, name)
        if name.startswith("crawl_") and name.endswith(".log") and os.path.getmtime(path) < limit:
            try:
                os.remove(path)
            except OSError:
                pass


def run_step(label, args, log):
    """스크립트 하나를 같은 파이썬으로 실행하고, 화면에 찍히는 내용은 모두 기록 파일로 보낸다."""
    log.write(f"\n===== {label}: python crawl/{' '.join(args)} ({now()}) =====\n")
    log.flush()
    started = time.time()
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
    try:
        code = subprocess.run([sys.executable, "-u", os.path.join(HERE, args[0]), *args[1:]],
                              cwd=PROJECT, stdout=log, stderr=subprocess.STDOUT,
                              stdin=subprocess.DEVNULL, env=env).returncode
    except OSError as e:
        log.write(f"실행하지 못했어요: {e}\n")
        code = -1
    minutes = (time.time() - started) / 60
    result = "끝" if code == 0 else f"실패(종료 코드 {code})"
    log.write(f"----- {label} {result}, {minutes:.0f}분\n")
    log.flush()
    return f"{label} {result} {minutes:.0f}분"


def main():
    today = datetime.now()
    steps = todays_steps(today, "--reviews" in sys.argv, "--texts" in sys.argv)
    plan = " → ".join(label for label, _ in steps)
    print(f"{today:%Y-%m-%d}({WEEKDAY_KO[today.weekday()]}) 자동 수집: {plan}")
    if "--plan" in sys.argv:
        return

    os.makedirs(LOG_DIR, exist_ok=True)
    if not take_lock():
        print("지난번 자동 수집이 아직 돌고 있어서 이번에는 건너뛰어요.")
        with open(os.path.join(LOG_DIR, "summary.txt"), "a", encoding="utf-8") as f:
            f.write(f"{now()}  건너뜀 (지난번 자동 수집이 아직 도는 중)\n")
        return

    log_path = os.path.join(LOG_DIR, f"crawl_{today:%Y-%m-%d}.log")
    print(f"자세한 기록: {os.path.relpath(log_path, PROJECT)}")
    results = []
    try:
        with open(log_path, "a", encoding="utf-8") as log:
            log.write(f"\n######## 자동 수집 시작 {now()} ({plan}) ########\n")
            for label, args in steps:
                print(f"  {label} 중...", flush=True)
                results.append(run_step(label, args, log))
                print(f"  {results[-1]}", flush=True)
            log.write(f"######## 자동 수집 끝 {now()} ########\n")
    except KeyboardInterrupt:
        results.append("중간에 멈춤")
        print("\n멈췄어요.")
    finally:
        release_lock()
        with open(os.path.join(LOG_DIR, "summary.txt"), "a", encoding="utf-8") as f:
            f.write(f"{now()}  " + " | ".join(results) + "\n")
        clean_old_logs()


if __name__ == "__main__":
    main()
