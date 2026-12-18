"""
살까말까 - Replit 배포용 데이터 묶음 만들기

  python deploy/make_snapshot.py

salkka.db 는 140MB 가 넘어 GitHub 에 그대로 올릴 수 없다(파일 하나 100MB 제한).
그래서 화면에 쓰지 않는 수집용 표를 빼고 압축해서 deploy/salkka.db.gz (40MB 안팎) 로 만든다.
Replit 처럼 GitHub 에서 코드를 가져온 곳에서는 app.py 가 처음 켜질 때 이 파일을 풀어 salkka.db 를 만든다.

배포한 사이트의 가격을 새로 하고 싶으면: PC 에서 이 스크립트를 다시 돌리고 GitHub 에 올린 뒤,
Replit 에서 가져오기(Git pull)와 다시 게시(Republish)를 한다.
"""
import gzip
import os
import shutil
import sqlite3
import time

DEPLOY_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_DIR = os.path.dirname(DEPLOY_DIR)
DB_PATH = os.path.join(PROJECT_DIR, "salkka.db")
OUT_PATH = os.path.join(DEPLOY_DIR, "salkka.db.gz")
TMP_PATH = os.path.join(DEPLOY_DIR, "snapshot.tmp.db")

# 수집할 때만 쓰는 표 (어디까지 모았는지, 건너뛴 게임 등). 화면(app.py)은 읽지 않는다
DROP_TABLES = ["candidates", "fetched_pages", "skipped", "review_checked"]


def mb(path):
    return os.path.getsize(path) / 1e6


def main():
    if not os.path.exists(DB_PATH):
        print("salkka.db 가 없어요. 먼저 데이터를 모아 주세요 (README '데이터 모으기').")
        return
    t = time.time()
    # backup: app.py 나 자동 수집이 DB 를 쓰는 중이어도 한 순간의 모습을 그대로 복사한다
    if os.path.exists(TMP_PATH):
        os.remove(TMP_PATH)
    src, dst = sqlite3.connect(DB_PATH), sqlite3.connect(TMP_PATH)
    src.backup(dst)
    src.close()
    names = {r[0] for r in dst.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    for table in DROP_TABLES:
        if table in names:
            dst.execute(f"DROP TABLE {table}")
    if "store_list" in names:      # 검색 목록 중 게임 표에 없는 것(무료 게임 등)은 화면에 안 나온다
        dst.execute("DELETE FROM store_list WHERE appid NOT IN (SELECT appid FROM games)")
    dst.commit()
    dst.execute("VACUUM")
    dst.close()
    with open(TMP_PATH, "rb") as f_in, gzip.open(OUT_PATH, "wb", compresslevel=9) as f_out:
        shutil.copyfileobj(f_in, f_out, 1 << 20)
    print(f"salkka.db {mb(DB_PATH):.0f}MB → 줄인 DB {mb(TMP_PATH):.0f}MB → {os.path.relpath(OUT_PATH, PROJECT_DIR)} "
          f"{mb(OUT_PATH):.1f}MB ({time.time() - t:.0f}초)")
    os.remove(TMP_PATH)
    if mb(OUT_PATH) > 95:
        print("주의: 100MB 에 가까워서 GitHub 에 올라가지 않을 수 있어요.")


if __name__ == "__main__":
    main()
