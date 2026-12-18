"""
살까말까 - 웹 서버
salkka.db 를 읽어서 게임 목록을 검색·필터·정렬하고, 한 번에 60개씩 나눠서 보내준다.
판단: 리뷰 반응이 나쁘면 보류, 아니면 지금 가격이 한국 스팀 역대 최저가와 거의 같을 때 지금 구매.
(역대 최저가는 crawl/update_lows.py 가 IsThereAnyDeal 에서 받아 둔다. 없으면 할인율로 판단)

실행:
  pip install flask
  python app.py
  → 브라우저에서 http://127.0.0.1:5000 접속

API
  /api/meta    전체 게임 수, 장르 목록, 수집 시각, 판단 기준, 모아보기별 게임 수
  /api/games   게임 목록. 쓸 수 있는 조건:
               q=검색어  genre=장르번호  verdict=buy|wait|hold|unknown
               ko=1(한국어 리뷰로 판단한 게임만)  adult=hide(성인 게임 빼기)
               view=ko_low|ko_high|drop|rise (모아보기: 한국 평가가 더 낮음/높음, 최근 평가가 나빠짐/좋아짐)
                    |wish (찜한 게임: wish 로 보낸 게임만)
               wish=게임번호,게임번호,…  브라우저에 저장한 찜 목록 (모아보기 '찜한 게임' 숫자와 view=wish 에 씀)
               sort=reviews|discount|ko|price|metacritic|release(최근 출시 순)
                    |gap(한국·영어권 반응 차이 큰 순)|trend(최근 평가 변화 큰 순)
               page=1  size=60
  /api/games/<appid>/history   게임 하나의 할인 기록 (price_history.py 참고), 리뷰 반응, 부정 리뷰 불만 비율
  /api/wish?ids=게임번호,…     찜한 게임들의 지금 가격과 판단 (찜한 게임 소식 알림에 씀)
  /api/games/<appid>/info      게임 하나의 자세한 정보, 열 때만 스팀에서 받아 옴 (game_info.py 참고)
"""
import gc
import gzip
import json
import math
import os
import re
import shutil
import sqlite3
import threading
import time
from datetime import datetime, timedelta

from flask import Flask, abort, jsonify, request, send_from_directory

import game_info
import price_history

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "salkka.db")
# GitHub 에는 salkka.db 대신 압축한 배포용 데이터만 올린다 (deploy/make_snapshot.py). Replit 에서 처음 켤 때 푼다
SNAPSHOT_PATH = os.path.join(BASE_DIR, "deploy", "salkka.db.gz")
# Replit 에서 돌고 있는지 (Replit 이 넣어 주는 환경 변수). 그때는 바깥에서 접속할 수 있게 열고, 디버그는 끈다
ON_REPLIT = bool(os.environ.get("REPL_ID") or os.environ.get("REPLIT_DEPLOYMENT"))

# ── 구매 판단 기준 ───────────────────────────────────
# 리뷰 반응이 나쁘면 보류, 아니면 지금 가격을 한국 스팀의 역대 최저가(IsThereAnyDeal 기록,
# crawl/update_lows.py 가 받아 둠)와 비교해서 지금 구매 / 세일 기다리기를 고른다.
NEAR_LOW = 10          # 할인 중이고 지금 가격이 역대 최저가보다 이 %까지만 비싸면 '역대 최저가와 거의 같음' → 지금 구매.
                       # 할인율이 역대 최대 할인율 이상이어도 지금 구매 (정가가 올라서 예전 최저가가 다시 안 나오는 게임)
BUY_DISCOUNT = 50      # 역대 최저가 기록이 없는 게임은 이 할인율 이상이면 "지금 구매"
HOLD_RATE = 70         # 판단 기준 언어의 긍정률이 이보다 낮으면 "보류"
                       # (스팀 등급에서 70% 미만은 '복합적' 이하, 70~79% 는 '대체로 긍정적')
GAP_WARN = 8           # 영어 긍정률 - 한국어 긍정률 이 이 이상이면 판단 옆에 주의 문구를 붙임 (보류로 바꾸지는 않음)
                       # 모아보기 '한국 평가가 더 낮음/높음'도 이 차이로 고른다
MIN_SAMPLE = 30        # 언어별 리뷰가 이보다 적으면 "표본 부족"으로 보고 판단에 쓰지 않음

# ── 최근 평가 변화 기준 ──────────────────────────────
# 최근 30일 긍정률과 전체 기간 긍정률의 차이. 업데이트, 가격 인상, 운영 문제로 반응이 갑자기 바뀐 게임을 찾는다
TREND_WARN = 10        # 이만큼(%p) 이상 낮으면 '최근 평가가 나빠짐', 높으면 '좋아짐'
TREND_MIN = 50         # 최근 30일 리뷰가 이보다 적으면 우연히 몰린 것일 수 있어서 보지 않음
TREND_DAYS = 14        # 최근 30일 수치를 받은 지 이 날짜보다 오래됐으면 '최근'이 아니라서 보지 않음

# ── 부정 리뷰 불만 분석 (crawl/review_topics.py 결과) ─────
# 게임마다 최근 부정 리뷰(한국어 200개, 영어 100개까지)에서 불만 종류(운영, 버그, 최적화 ...)를 찾아,
# 언어마다 불만이 나온 횟수 전체를 100으로 놓은 비율(불만 중 비중)을 비교한다.
# (영어 리뷰가 평균 3배 길어서 '리뷰 중 몇 %가 말했나'로 비교하면 영어 쪽이 모든 불만에서 높게 나온다)
# 같은 불만이라도 언어마다 늘 나오는 차이가 있다 (예: 한국어 불만은 보통 번역 얘기가 6%p 많고 가격 얘기가 7%p 적다).
# 그래서 '한국에서 특히 많은 불만'은 그 게임의 차이가 다른 게임들의 평균 차이보다 큰지로 본다.
TOPIC_MIN = 20         # 불만이 하나라도 걸린 리뷰가 언어별로 이보다 적으면 비교하지 않음
TOPIC_HOT = 10         # (한국어 비중 - 영어 비중)이 다른 게임들의 평균 차이보다 이만큼(%p) 이상 크면 '한국에서 특히 많은 불만'
TOPIC_Z = 2.33         # 그 차이가 우연히 생길 확률이 1%보다 작을 때만 (z 값. 리뷰 수가 적으면 차이가 커도 우연일 수 있다)
TOPIC_HOT_MIN = 5      # 그 불만을 말한 한국어 리뷰가 이보다 적으면 빼기

# ── 화면 설정 ────────────────────────────────────────
PAGE_SIZE = 60         # 한 번에 보내는 게임 수 (최대 120)
MIN_GENRE_GAMES = 100  # 게임이 이보다 적은 장르(소프트웨어 분류 등)는 장르 목록에서 숨김
HIGHLIGHT_MIN_KO = 1000  # 첫 화면 맨 위에 소개할 게임은 한국어 리뷰가 이 개수 이상인 게임에서 고름

# ── 성인 표시 기준 ──────────────────────────────────
# 스팀 검색 목록의 인기 사용자 태그(많이 붙은 순 7개 안팎)로 고른다. crawl_store.py 가 store_list 에 저장한다.
# '선정적 콘텐츠'나 '노출' 하나만으로는 GTA V, 사이버펑크 같은 일반 게임도 걸려서, 둘이 함께 있을 때만 센다.
TAG_HENTAI, TAG_SEXUAL, TAG_NUDITY = 9130, 12095, 6650
DESC_ADULT = {3, 4}    # 스팀 콘텐츠 설명 3: 성인 전용 성적 콘텐츠, 4: 잦은 노출이나 성적 콘텐츠

app = Flask(__name__, static_folder="static")
app.json.compact = True   # debug 모드에서도 JSON 을 줄바꿈·들여쓰기 없이 보내서 응답을 작게 (60개에 약 40% 작아짐)


def query(sql, args=()):
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    rows = [dict(r) for r in conn.execute(sql, args)]
    conn.close()
    return rows


def review_stats(pos, neg):
    total = pos + neg
    return {
        "positive": pos,
        "negative": neg,
        "total": total,
        "rate": round(pos / total * 100, 1) if total else None,
    }


def pct_int(rate):
    """화면에 보이는 정수 긍정률 (93.5 → 94). 화면(toFixed)처럼 .5 는 올린다.
    차이도 이 정수끼리 빼야 '영어 94%, 한국 58%, 36%p 낮음'처럼 화면의 숫자끼리 맞는다"""
    return math.floor(rate + 0.5)


def gap_of(rv):
    """영어 긍정률 - 한국어 긍정률 (%p). 양수면 한국 평가가 더 낮다. 둘 중 하나라도 표본이 부족하면 None"""
    ko, en = rv.get("koreana"), rv.get("english")
    if not ko or not en or ko["total"] < MIN_SAMPLE or en["total"] < MIN_SAMPLE:
        return None
    return pct_int(en["rate"]) - pct_int(ko["rate"])


def trend_of(rv, recent_at, fresh_after):
    """최근 30일 긍정률 - 전체 기간 긍정률 (%p). 음수면 최근 평가가 나빠졌다.
    최근 30일 리뷰가 TREND_MIN 개보다 적거나, 그 수치를 받은 날이 fresh_after 보다 오래됐으면 None"""
    rec, al = rv.get("recent"), rv.get("all")
    if not rec or not al or rec["total"] < TREND_MIN or al["total"] < MIN_SAMPLE:
        return None
    if not recent_at or recent_at < fresh_after:     # 날짜는 '2026-12-15T15:28:30' 꼴이라 글자 비교로 충분
        return None
    return pct_int(rec["rate"]) - pct_int(al["rate"])


def sample_info(game):
    """어느 리뷰로 판단할지 정한다. 한국어 → 영어 → 전체 언어 순서로, 표본이 충분한 것을 쓴다.
    리뷰가 많지 않은 게임은 스팀이 언어별 수를 안 보여줘서 한국어·영어 값이 아예 없을 수 있다."""
    rv = game["reviews"]
    ko_n = rv.get("koreana", {}).get("total", 0)
    en_n = rv.get("english", {}).get("total", 0)
    all_n = rv.get("all", {}).get("total", 0)
    if ko_n >= MIN_SAMPLE:
        return {"code": "ok", "basis": "koreana", "label": "", "note": ""}
    ko_why = f"한국어 리뷰가 {ko_n}개뿐이라" if "koreana" in rv else "스팀이 한국어 리뷰 수를 따로 보여주지 않는 게임이라"
    if en_n >= MIN_SAMPLE:
        return {"code": "ko_low", "basis": "english", "label": "한국어 표본 부족",
                "note": f"{ko_why} 영어 리뷰로 판단했어요"}
    if all_n >= MIN_SAMPLE:
        return {"code": "lang_low", "basis": "all", "label": "언어별 표본 부족",
                "note": f"{ko_why} 전체 언어 리뷰 {all_n:,}개로 판단했어요"}
    return {"code": "low", "basis": None, "label": "표본 부족",
            "note": f"리뷰가 {all_n}개뿐이라 가격만 보고 판단했어요"}


def judge(game):
    """가격 + 리뷰 반응으로 '지금 구매 / 세일 기다리기 / 보류' 판단.
    한국 반응이 해외보다 많이 낮거나 최근 평가가 나빠진(보류는 좋아진) 게임은 판단은 그대로 두고 이유에 덧붙인다.
    (최근 평가는 모든 언어를 합친 수라서, 다른 나라에서만 생긴 문제로 떨어졌을 수도 있다)"""
    basis = game["sample"]["basis"]

    if not game["price_available"]:
        return {"code": "unknown", "label": "가격 정보 없음",
                "reason": "스팀에서 단품 가격을 받지 못했어요"}
    if basis:
        rate = game["reviews"][basis]["rate"]
        who = {"koreana": "한국 유저", "english": "영어권 유저", "all": "전체 유저"}[basis]
        if rate < HOLD_RATE:
            reason = f"{who} 긍정률이 {rate:.0f}%로 낮아요"
            if game["trend"] is not None and game["trend"] >= TREND_WARN:
                reason += ". 다만 최근 평가는 좋아졌어요"     # 출시 초 문제를 고쳐서 회복 중인 게임
            return {"code": "hold", "label": "보류", "reason": reason}

    # 판단은 바꾸지 않고 이유에만 덧붙이는 주의 사항
    gap = game["gap"] if basis == "koreana" and game["gap"] is not None and game["gap"] >= GAP_WARN else None
    worse = game["trend"] is not None and game["trend"] <= -TREND_WARN

    code, reason = price_call(game)
    if code == "buy":
        if gap and worse:
            reason += f". 다만 한국 반응이 해외보다 {gap}%p 낮고, 최근 평가도 나빠졌어요"
        elif gap:
            reason += f". 다만 한국 반응이 해외보다 {gap}%p 낮아요"
        elif worse:
            reason += ". 다만 최근 평가가 나빠졌어요"
        elif basis:
            reason += ". 반응도 좋아요"           # 리뷰가 너무 적으면 반응은 말하지 않는다
        return {"code": "buy", "label": "지금 구매", "reason": reason}
    if gap:
        reason += f". 한국 반응은 해외보다 {gap}%p 낮아요"
    if worse:
        reason += ". 최근 평가도 나빠졌어요" if gap else ". 최근 평가가 나빠졌어요"
    return {"code": "wait", "label": "세일 기다리기", "reason": reason}


def price_call(game):
    """가격만 보고 고른 판단과 그 이유: ("buy" 또는 "wait", 문장).
    역대 최저가 기록이 있으면 그와 비교하고, 없으면 할인율(BUY_DISCOUNT)로 본다."""
    d, final, low = game["discount"], game["final_price"], game["low"]
    if not low:
        if d >= BUY_DISCOUNT:
            return "buy", f"{d}% 할인 중이에요"
        return "wait", (f"할인이 {d}%라 더 기다려볼 만해요" if d > 0 else "지금은 정가예요")

    lp, lc = low["price"], low["cut"]
    if d > 0 and final <= lp:                        # 역대 최저가와 같거나, ITAD 가 아직 못 본 새 최저가
        return "buy", f"{d}% 할인 중이고 역대 최저가예요"
    if d == 0 and final < lp:
        # 할인도 안 하는데 기록보다 싸면, 정가가 크게 바뀌었거나 ITAD 기록이 다른 상품(에디션)의 것일 수 있다.
        # 실제 DB 에서 15개 정도이고 대부분 후자로 보여서 비교하지 않는다
        return "wait", "지금은 정가예요"
    if d > 0 and final <= lp * (1 + NEAR_LOW / 100):
        return "buy", f"{d}% 할인 중이고 역대 최저가({lp:,}원)와 거의 같아요"
    if d > 0 and d >= lc:                            # 정가가 올라서 가격은 높지만 할인율은 역대 최대
        return "buy", f"{d}% 할인으로 역대 가장 큰 할인이에요"
    if d > 0:
        return "wait", f"{d}% 할인 중이지만 역대 최저가는 {lc}% 할인이었어요"
    if lc > 0:
        return "wait", f"지금은 정가예요. 역대 최저가는 {lc}% 할인이었어요"
    return "wait", "아직 할인한 적이 없어요"


_NOT_WORD = re.compile(r"[\W_]+")


def norm(text):
    """검색용: 소문자로 바꾸고 띄어쓰기, 문장부호, ™ ® 같은 기호를 없앤다.
    ('엘든 링' = '엘든링', 'HELLDIVERS™ 2' = 'helldivers 2', 'Half-Life 2: Episode' = 'half life 2 episode')"""
    return _NOT_WORD.sub("", (text or "").lower())


def is_adult(tagids, descids):
    """인기 태그에 '헨타이'가 있거나, '선정적 콘텐츠'와 '노출'이 함께 있거나, 성인용 콘텐츠 설명이 붙은 게임"""
    tags = set(json.loads(tagids or "[]"))
    return (TAG_HENTAI in tags or {TAG_SEXUAL, TAG_NUDITY} <= tags
            or bool(DESC_ADULT & set(json.loads(descids or "[]"))))


_KO_DATE = re.compile(r"(\d{4})년\s*(\d{1,2})월(?:\s*(\d{1,2})일)?")


def release_of(text):
    """'2020년 12월 9일' → (20201209, '2020-12-09'). 날짜가 없거나 '출시 예정'이면 (0, None)"""
    m = _KO_DATE.search(text or "")
    if not m:
        return 0, None
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)
    return y * 10000 + mo * 100 + d, (f"{y:04d}-{mo:02d}-{d:02d}" if d else f"{y:04d}-{mo:02d}")


# ── 모아보기: 다른 사이트에는 없는, 반응이 엇갈리는 게임 묶음 ──────
# 이름: 그 묶음에 들어가는 조건. 게임마다 읽을 때 한 번만 따져서 g["_views"] 에 넣어 둔다
VIEWS = {
    "ko_low":  lambda g: g["gap"] is not None and g["gap"] >= GAP_WARN,       # 한국 평가가 더 낮음
    "ko_high": lambda g: g["gap"] is not None and g["gap"] <= -GAP_WARN,      # 한국 평가가 더 높음
    "drop":    lambda g: g["trend"] is not None and g["trend"] <= -TREND_WARN,  # 최근 평가가 나빠짐
    "rise":    lambda g: g["trend"] is not None and g["trend"] >= TREND_WARN,   # 최근 평가가 좋아짐
}


def load_games():
    """DB 에서 모든 게임을 읽고 판단까지 붙인다. (10만 개에 1초 남짓)
    읽을 줄이 수십만 개라서 dict 대신 튜플로 읽고, 연결도 한 번만 연다.
    장르는 게임마다 새로 만들지 않고 같은 장르 객체를 같이 쓴다."""
    conn = sqlite3.connect(DB_PATH, timeout=30)
    try:
        def has_table(name):
            return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
                                (name,)).fetchone() is not None

        # 게임마다 가장 최근에 저장된 가격 한 줄만 사용
        base = conn.execute("""
            SELECT g.appid, g.name, g.metacritic, g.korean_support,
                   g.release_date, g.header_image,
                   p.initial_price, p.final_price, p.discount, p.price_source, p.fetched_at
            FROM games g
            LEFT JOIN price_history p ON p.rowid = (
                SELECT rowid FROM price_history
                WHERE appid = g.appid ORDER BY fetched_at DESC LIMIT 1
            )
        """).fetchall()

        reviews, recent_at = {}, {}
        for appid, lang, pos, neg, at in conn.execute(
                "SELECT appid, language, positive, negative, fetched_at FROM review_summary"):
            reviews.setdefault(appid, {})[lang] = review_stats(pos, neg)
            if lang == "recent":
                recent_at[appid] = at          # '최근 30일'이 언제부터 30일인지 알려면 받은 날이 필요하다

        genres = {}
        if has_table("game_genres"):
            shared = {gid: {"id": gid, "name": name} for gid, name in conn.execute("SELECT id, name FROM genres")}
            for appid, gid in conn.execute("SELECT appid, genre_id FROM game_genres ORDER BY appid, genre_id"):
                if gid in shared:
                    genres.setdefault(appid, []).append(shared[gid])

        # 스팀 검색 목록: 영어 이름(한글 이름으로 저장된 게임을 영어로도 찾게)과 성인 표시용 태그
        name_en, adult = {}, set()
        if has_table("store_list"):
            has_tags = "tagids" in {r[1] for r in conn.execute("PRAGMA table_info(store_list)")}
            sql = ("SELECT appid, name, tagids, descids FROM store_list" if has_tags
                   else "SELECT appid, name, NULL, NULL FROM store_list")   # crawl_store.py 를 고치기 전 DB
            for appid, name_e, tagids, descids in conn.execute(sql):
                name_en[appid] = name_e
                if (tagids or descids) and is_adult(tagids, descids):
                    adult.add(appid)

        # 한국 스팀 역대 최저가 (crawl/update_lows.py). 아직 안 받았으면 비어 있고, 판단은 할인율 기준으로 한다
        lows = {}
        if has_table("itad_low"):
            for appid, price, regular, cut, low_at in conn.execute(
                    "SELECT appid, price, regular, cut, low_at FROM itad_low WHERE price > 0"):
                lows[appid] = {"price": price, "regular": regular, "cut": cut or 0,
                               "at": (low_at or "")[:10] or None}

        # 부정 리뷰 불만 분석 (crawl/review_topics.py). 아직 안 했으면 비어 있다
        topics, examples = {}, {}
        if has_table("review_topics"):
            TOPIC_LABELS.clear()
            for topic, label in conn.execute("SELECT topic, label FROM review_topic_labels ORDER BY ord"):
                TOPIC_LABELS[topic] = label
            cols = {r[1] for r in conn.execute("PRAGMA table_info(review_topics)")}
            topical_col = "topical" if "topical" in cols else "total"      # 예전 표에는 topical 칸이 없다
            for appid, lang, topic, hits, total, topical in conn.execute(
                    f"SELECT appid, language, topic, hits, total, {topical_col} FROM review_topics"):
                side = topics.setdefault(appid, {}).setdefault(lang, {"total": total, "topical": topical, "hits": {}})
                side["hits"][topic] = hits
            for appid, topic, text, votes in conn.execute(
                    "SELECT appid, topic, excerpt, votes_up FROM review_topic_examples"):
                examples.setdefault(appid, {})[topic] = {"text": text, "votes": votes}
    finally:
        conn.close()

    fresh_after = (datetime.now() - timedelta(days=TREND_DAYS)).isoformat(timespec="seconds")
    games = []
    for appid, name, metacritic, ko_sup, release, header, initial, final, discount, source, fetched in base:
        initial = initial or 0
        g_genres = genres.get(appid, [])
        rel_key, rel_day = release_of(release)
        rv = reviews.get(appid, {})
        g = {
            "appid": appid, "name": name, "metacritic": metacritic, "korean_support": bool(ko_sup),
            "release_date": release, "release": rel_day, "adult": appid in adult, "header_image": header,
            "initial_price": initial, "final_price": final or 0, "discount": discount or 0,
            "price_source": source, "fetched_at": fetched,
            "price_available": initial > 0,
            "reviews": rv,
            "genres": g_genres,
            "gap": gap_of(rv),                                    # 영어 - 한국어 긍정률 (%p)
            "trend": trend_of(rv, recent_at.get(appid), fresh_after),   # 최근 30일 - 전체 긍정률 (%p)
            "low": lows.get(appid),                               # 한국 스팀 역대 최저가 {price, regular, cut, at}
        }
        g["sample"] = sample_info(g)
        g["verdict"] = judge(g)
        # 아래 _ 로 시작하는 값은 서버 안에서 검색·필터에만 쓰고 화면으로는 보내지 않는다
        g["_search"] = norm(name) + " " + norm(name_en.get(appid, ""))
        g["_genre_ids"] = {x["id"] for x in g_genres}
        g["_release"] = rel_key          # 최근 출시 순 정렬용 (날짜 모르면 0이라 맨 뒤)
        g["_views"] = tuple(v for v, test in VIEWS.items() if test(g))   # 이 게임이 들어가는 모아보기
        g["_recent_at"] = recent_at.get(appid)
        g["_topics"] = topic_shares(topics.get(appid))                 # 자세히 보기에 보낼 불만 비율
        g["_examples"] = examples.get(appid, {})
        games.append(g)

    # '한국에서 특히 많은 불만'은 다른 게임들의 평균 차이와 비교해야 해서, 모든 게임을 읽은 뒤에 정한다
    TOPIC_BASE.clear()
    TOPIC_BASE.update(topic_baseline(games))
    for g in games:
        tp = g["_topics"]
        if tp:
            tp["hot"] = hot_topics(tp, TOPIC_BASE)
        # 카드에 한 줄: 한국 평가가 더 낮은 게임이면, 한국어 부정 리뷰가 특히 많이 말하는 불만
        hot = tp["hot"] if tp else []
        g["ko_topic"] = hot[0] if hot and "ko_low" in g["_views"] else None
    return games


TOPIC_LABELS = {}      # 불만 종류 번호 → 화면 이름 (review_topic_labels 에서 읽음)
TOPIC_BASE = {}        # 불만 종류 번호 → 두 언어를 비교할 수 있는 모든 게임의 (한국어 비중 - 영어 비중) 평균 (0~1)


def topic_shares(tp):
    """한 게임의 불만 비중 (언어마다 불만이 나온 횟수 전체를 100으로). 불만이 걸린 리뷰가 TOPIC_MIN 개 이상인 언어만.
    {"ko_total", "en_total", "ko_topical", "en_topical", "ko_sum", "en_sum",
     "rows": [{topic, label, ko, en, ko_hits, en_hits}, ...] (한국어 비중 큰 순), "hot": [] (load_games 가 채움)}"""
    if not tp:
        return None
    ko, en = tp.get("koreana"), tp.get("english")
    if not ko or ko["topical"] < TOPIC_MIN:
        return None
    en_ok = bool(en) and en["topical"] >= TOPIC_MIN
    ko_sum = sum(ko["hits"].values()) or 1
    en_sum = (sum(en["hits"].values()) or 1) if en_ok else 0
    rows = []
    for topic, label in TOPIC_LABELS.items():
        k_hits = ko["hits"].get(topic, 0)
        e_hits = en["hits"].get(topic, 0) if en_ok else None
        rows.append({"topic": topic, "label": label,
                     "ko": round(k_hits / ko_sum * 100),
                     "en": round(e_hits / en_sum * 100) if en_ok else None,
                     "ko_hits": k_hits, "en_hits": e_hits})
    rows.sort(key=lambda r: (-r["ko"], -(r["en"] or 0)))
    return {"ko_total": ko["total"], "en_total": (en or {}).get("total", 0),
            "ko_topical": ko["topical"], "en_topical": (en or {}).get("topical", 0),
            "ko_sum": ko_sum, "en_sum": en_sum, "rows": rows, "hot": []}


def topic_baseline(games):
    """불만마다, 두 언어를 비교할 수 있는 모든 게임의 (한국어 비중 - 영어 비중) 평균. 게임 하나에 한 표씩"""
    sums, n = {}, 0
    for g in games:
        tp = g["_topics"]
        if not tp or not tp["en_sum"]:
            continue
        n += 1
        for r in tp["rows"]:
            sums[r["topic"]] = sums.get(r["topic"], 0) + r["ko_hits"] / tp["ko_sum"] - r["en_hits"] / tp["en_sum"]
    return {t: v / n for t, v in sums.items()} if n else {}


def hot_topics(tp, base):
    """'한국에서 특히 많은 불만': (한국어 비중 - 영어 비중)이 다른 게임들의 평균 차이보다 TOPIC_HOT %p 이상 크고,
    두 비율의 차이로 본 z 값이 TOPIC_Z 이상이라 우연이라고 보기 어려운 것. 평균보다 많이 큰 순서로"""
    if not tp["en_sum"]:
        return []
    hot = []
    for r in tp["rows"]:
        k, e = r["ko_hits"] / tp["ko_sum"], r["en_hits"] / tp["en_sum"]
        b = base.get(r["topic"], 0)
        r["base"] = round(b * 100)          # 화면에서 '다른 게임은 보통 …'과 '차이는 나 보이지만 우연일 수 있음'에 쓴다
        extra = k - e - b
        spread = math.sqrt(k * (1 - k) / tp["ko_sum"] + e * (1 - e) / tp["en_sum"])
        if (k > e and extra * 100 >= TOPIC_HOT and r["ko_hits"] >= TOPIC_HOT_MIN
                and spread > 0 and extra / spread >= TOPIC_Z):
            hot.append({**r, "extra": round(extra * 100)})
    return sorted(hot, key=lambda r: -r["extra"])


def topic_summary(games):
    """모아보기 '한국 평가가 더 낮음' 게임들과 나머지 게임에서, 불만마다 (한국어 비율 - 영어 비율) 평균.
    두 언어를 비교할 수 있는 게임만 센다. 한국 평가가 더 낮은 게임에서만 크게 벌어지는 불만이 있으면 '한국에서만 낮은 이유' 후보.
    "top": 두 묶음의 차이가 가장 큰 불만 (실제로는 2%p 안팎이라, 불만 종류로는 이유가 갈리지 않는다는 결과가 나온다)"""
    groups = {"ko_low": [], "others": []}
    for g in games:
        tp = g["_topics"]
        if tp and tp["en_sum"]:
            groups["ko_low" if "ko_low" in g["_views"] else "others"].append(tp)
    if not groups["ko_low"] or not groups["others"]:
        return None
    def mean_gap(tps, topic):
        vals = [r["ko"] - r["en"] for tp in tps for r in tp["rows"] if r["topic"] == topic]
        return round(sum(vals) / len(vals), 1) if vals else 0
    def mean_share(tps, topic, side):
        vals = [r[side] for tp in tps for r in tp["rows"] if r["topic"] == topic]
        return round(sum(vals) / len(vals)) if vals else 0
    rows = [{"topic": t, "label": label,
             "diff": mean_gap(groups["ko_low"], t), "others_diff": mean_gap(groups["others"], t),
             "ko": mean_share(groups["ko_low"], t, "ko"), "en": mean_share(groups["ko_low"], t, "en")}
            for t, label in TOPIC_LABELS.items()]
    rows.sort(key=lambda r: -r["diff"])
    top = max(rows, key=lambda r: abs(r["diff"] - r["others_diff"]))
    return {"games": len(groups["ko_low"]), "others": len(groups["others"]), "rows": rows,
            "top": {"label": top["label"], "gap": round(top["diff"] - top["others_diff"], 1)}}


# ── 캐시: DB 파일이 바뀌었을 때만 다시 읽는다 ─────────
_cache = {"stamp": None, "games": [], "by_id": {}}
_lock = threading.Lock()


def db_stamp():
    stamp = []
    for path in (DB_PATH, DB_PATH + "-wal"):   # 수집 중에는 -wal 파일에 먼저 쌓인다
        stamp.append(os.path.getmtime(path) if os.path.exists(path) else 0)
    return tuple(stamp)


def ensure_db():
    """salkka.db 가 없고 배포용 압축본이 있으면 풀어 둔다 (GitHub 에서 가져온 Replit 에서 처음 켤 때 한 번)"""
    if os.path.exists(DB_PATH) or not os.path.exists(SNAPSHOT_PATH):
        return
    t = time.perf_counter()
    tmp = DB_PATH + ".unpacking"
    with gzip.open(SNAPSHOT_PATH, "rb") as src, open(tmp, "wb") as dst:
        shutil.copyfileobj(src, dst, 1 << 20)
    os.replace(tmp, DB_PATH)        # 다 푼 뒤에 이름을 바꿔서, 반쯤 풀린 파일을 읽는 일이 없게
    print(f"[살까말까] 배포용 데이터를 풀었어요 ({time.perf_counter() - t:.1f}초)")


def all_games():
    with _lock:
        if _cache["stamp"] is None:
            ensure_db()
        stamp = db_stamp()
        if _cache["stamp"] != stamp:
            t = time.perf_counter()
            # 객체를 수십만 개 한꺼번에 만들 때는 파이썬의 메모리 정리(gc)가 계속 끼어들어 느려진다.
            # 읽는 동안만 잠깐 멈췄다가 다시 켠다
            gc.disable()
            try:
                games = load_games()
            finally:
                gc.enable()
            _cache["games"] = games
            _cache["by_id"] = {g["appid"]: g for g in games}
            _cache["stamp"] = stamp
            print(f"[살까말까] 게임 {len(games):,}개를 읽었어요 ({time.perf_counter() - t:.1f}초)")
        return _cache["games"]


def warm_up():
    """서버를 켜자마자 게임 목록을 미리 읽어 둔다. 그래서 브라우저를 처음 열 때 기다리지 않는다.
    읽는 동안 들어온 요청은 _lock 에서 기다렸다가 다 읽은 목록을 그대로 쓴다."""
    threading.Thread(target=all_games, daemon=True).start()


def game_by_id(appid):
    all_games()
    return _cache["by_id"].get(appid)


SORTS = {
    # 이름: (정렬 값, 큰 값부터인지)
    "reviews":    (lambda g: g["reviews"].get("all", {}).get("total", 0), True),
    "discount":   (lambda g: g["discount"], True),
    # 한국어 표본이 부족한 게임은 긍정률이 믿을 만하지 않아서 뒤로 보낸다
    "ko":         (lambda g: g["reviews"]["koreana"]["rate"] if g["sample"]["code"] == "ok" else -1, True),
    "price":      (lambda g: g["final_price"] if g["price_available"] else float("inf"), False),
    "metacritic": (lambda g: g["metacritic"] or -1, True),
    "release":    (None, True),    # 오늘 날짜가 필요해서 요청 때 release_sort_key() 로 만든다
    # 반응 차이·변화는 크기(절댓값)로 줄 세운다. 모아보기 안에서는 그 방향으로 차이가 큰 순서가 된다.
    # 차이가 같으면 리뷰가 많은(더 믿을 만한) 게임을 앞에, 값이 없는 게임은 맨 뒤에
    "gap":        (lambda g: (abs(g["gap"]), g["reviews"]["koreana"]["total"]) if g["gap"] is not None else (-1, 0), True),
    "trend":      (lambda g: (abs(g["trend"]), g["reviews"]["recent"]["total"]) if g["trend"] is not None else (-1, 0), True),
}


def release_sort_key():
    """최근 출시 순: 이미 나온 게임을 최근 것부터. 아직 안 나온(예약 판매) 게임과 날짜를 모르는 게임은 맨 뒤"""
    today = int(time.strftime("%Y%m%d"))
    return lambda g: g["_release"] if 0 < g["_release"] <= today else 0


def public(game):
    return {k: v for k, v in game.items() if not k.startswith("_")}


@app.route("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


def pick_highlight(games):
    """첫 화면 맨 위에 보여줄 게임: 한국어 리뷰가 충분한 게임 중 영어권과 반응 차이가 가장 큰 게임"""
    best = None
    for g in games:
        ko, en = g["reviews"].get("koreana"), g["reviews"].get("english")
        if not ko or not en or ko["total"] < HIGHLIGHT_MIN_KO or en["total"] < MIN_SAMPLE:
            continue
        gap = en["rate"] - ko["rate"]
        if best is None or gap > best[0]:
            best = (gap, g)
    return public(best[1]) if best else None


@app.route("/api/meta")
def api_meta():
    games = all_games()
    counts, names = {}, {}
    for g in games:
        for x in g["genres"]:
            counts[x["id"]] = counts.get(x["id"], 0) + 1
            names[x["id"]] = x["name"]
    genres = [{"id": i, "name": names[i], "count": n}
              for i, n in sorted(counts.items(), key=lambda kv: -kv[1]) if n >= MIN_GENRE_GAMES]
    price_times = sorted(g["fetched_at"] for g in games if g["fetched_at"])
    return jsonify({
        "total": len(games),
        "genres": genres,
        "highlight": pick_highlight(games),
        # 가격을 마지막으로 확인한 시각. update_prices.py 를 돌리면 둘 다 오늘로 바뀐다
        "price_newest": price_times[-1] if price_times else "",
        "price_oldest": price_times[0] if price_times else "",
        "review_newest": query("SELECT MAX(fetched_at) AS t FROM review_summary")[0]["t"] or "",
        # 성인 표시가 붙은 게임 수. 0이면(태그를 아직 안 모았으면) 화면에서 '성인 게임 숨기기'를 감춘다
        "adult_total": sum(1 for g in games if g["adult"]),
        "views": view_counts(games),         # 모아보기마다 들어가는 게임 수 (조건 없이 전체)
        # 역대 최저가 기록이 있는 게임 수. 0이면(update_lows.py 를 아직 안 돌렸으면) 화면의 기준 설명이 예전대로 나온다
        "low_total": sum(1 for g in games if g["low"]),
        # 부정 리뷰 불만 분석: 모아보기 '한국 평가가 더 낮음'을 고르면 설명 아래에 보여 준다 (분석 전이면 null)
        "topic_summary": topic_summary(games),
        "criteria": {"buy_discount": BUY_DISCOUNT, "hold_rate": HOLD_RATE, "near_low": NEAR_LOW,
                     "gap_warn": GAP_WARN, "min_sample": MIN_SAMPLE,
                     "trend_warn": TREND_WARN, "trend_min": TREND_MIN, "trend_days": TREND_DAYS,
                     "topic_min": TOPIC_MIN, "topic_hot": TOPIC_HOT, "topic_z": TOPIC_Z},
    })


def view_counts(games):
    counts = dict.fromkeys(VIEWS, 0)
    for g in games:
        for v in g["_views"]:           # 대부분의 게임은 비어 있어서 금방 끝난다
            counts[v] += 1
    return counts


WISH_MAX = 500         # 찜 목록으로 한 번에 받는 게임 수 상한 (주소가 너무 길어지지 않게)


def parse_wish(text):
    """'123,456,…' → {123, 456, …}. 찜 목록은 서버에 저장하지 않고, 브라우저가 매번 게임 번호만 보낸다"""
    ids = set()
    for part in text.split(","):
        part = part.strip()
        if part.isdigit():
            ids.add(int(part))
            if len(ids) >= WISH_MAX:
                break
    return ids


@app.route("/api/games")
def api_games():
    a = request.args
    q = norm(a.get("q", ""))
    genre = a.get("genre", type=int)
    verdict = a.get("verdict", "")
    if verdict not in ("buy", "wait", "hold", "unknown"):
        verdict = ""
    wish = parse_wish(a.get("wish", ""))
    view = a.get("view", "")
    if view not in VIEWS and view != "wish":      # wish: 모아보기 '찜한 게임' (브라우저가 보낸 게임 번호만)
        view = ""
    ko_only = a.get("ko") == "1"
    hide_adult = a.get("adult") == "hide"
    sort = a.get("sort", "reviews")
    page = max(a.get("page", 1, type=int), 1)
    size = min(max(a.get("size", PAGE_SIZE, type=int), 1), 120)

    games = all_games()
    if q:
        games = [g for g in games if q in g["_search"]]
    if genre:
        games = [g for g in games if genre in g["_genre_ids"]]
    if ko_only:
        games = [g for g in games if g["sample"]["code"] == "ok"]
    if hide_adult:
        games = [g for g in games if not g["adult"]]

    # 버튼 옆 숫자: 판단 버튼은 판단 조건만, 모아보기 버튼은 모아보기 조건만 빼고 나머지 조건이 적용된 개수
    if view == "wish":
        in_view = [g for g in games if g["appid"] in wish]
    else:
        in_view = [g for g in games if view in g["_views"]] if view else games
    in_verdict = [g for g in games if g["verdict"]["code"] == verdict] if verdict else games
    counts = {"all": len(in_view), "buy": 0, "wait": 0, "hold": 0, "unknown": 0}
    for g in in_view:
        counts[g["verdict"]["code"]] += 1
    views = view_counts(in_verdict)
    views["wish"] = sum(1 for g in in_verdict if g["appid"] in wish) if wish else 0

    games = [g for g in in_view if g["verdict"]["code"] == verdict] if verdict else in_view

    key, desc = SORTS.get(sort, SORTS["reviews"])
    games = sorted(games, key=key or release_sort_key(), reverse=desc)

    start = (page - 1) * size
    items = games[start:start + size]
    return jsonify({
        "total": len(games),
        "counts": counts,
        "views": views,
        "page": page,
        "size": size,
        "has_more": start + size < len(games),
        "items": [public(g) for g in items],
    })


@app.route("/api/games/<int:appid>/history")
def api_history(appid):
    """카드 아래를 눌렀을 때 보여줄 할인 기록. ITAD 키가 있으면 ITAD 기록, 없으면 우리가 모은 기록."""
    game = game_by_id(appid)
    if not game:
        abort(404)
    data = price_history.build_history(DB_PATH, appid)
    if not data:
        abort(404)
    # 차트 맨 오른쪽(지금)은 목록에 보이는 가격과 같아야 해서, 우리 DB의 최신 가격도 같이 보낸다
    cur = {"price": game["final_price"], "regular": game["initial_price"],
           "cut": game["discount"], "t": game["fetched_at"]}
    data["current"] = cur
    # 패널 오른쪽의 리뷰 반응 표에 쓴다 (한국어, 영어, 전체 언어, 최근 30일)
    data["reviews"] = game["reviews"]
    data["sample"] = game["sample"]
    data["gap"], data["trend"] = game["gap"], game["trend"]
    data["recent_at"] = game["_recent_at"]     # '최근 30일'을 받은 날 (그날부터 거꾸로 30일)
    # 부정 리뷰 불만 비율과 한국어 예문 (분석 전이거나 리뷰가 적으면 null)
    tp = game["_topics"]
    data["topics"] = {**tp, "examples": game["_examples"]} if tp else None
    # 우리 DB의 오늘 가격이 기록보다 싸거나 할인이 크면, 최저가·최대 할인 칸도 오늘 값으로 맞춘다
    stats = data["stats"]
    if game["price_available"] and cur["t"]:
        if cur["price"] < stats["low"]["price"]:
            stats["low"] = {"t": cur["t"], "price": cur["price"], "cut": cur["cut"]}
        if cur["cut"] > stats["max_cut"]["cut"]:
            stats["max_cut"] = {"t": cur["t"], "price": cur["price"], "cut": cur["cut"]}
    data["name"] = game["name"]
    return jsonify(data)


@app.route("/api/wish")
def api_wish():
    """찜한 게임들의 지금 가격과 판단. 브라우저는 찜할 때(또는 지난번 확인 때) 적어 둔 값과 비교해서
    할인 시작, 역대 최저가, '지금 구매'로 바뀜 같은 소식을 맨 위에 알려 준다. 찜 목록은 서버에 저장하지 않는다."""
    keep = ("appid", "name", "final_price", "initial_price", "discount", "price_available", "verdict", "low")
    items = []
    for appid in parse_wish(request.args.get("ids", "")):
        g = game_by_id(appid)
        if g:
            items.append({k: g[k] for k in keep})
    return jsonify({"items": items})


@app.route("/api/games/<int:appid>/info")
def api_info(appid):
    """'자세히 보기' 아래쪽 게임 정보. 그 게임의 스팀 상세 정보를 이때만 받아 온다 (7일 저장)."""
    game = game_by_id(appid)
    if not game:
        abort(404)
    return jsonify(game_info.build_info(appid, game))


if __name__ == "__main__":
    DEBUG = not ON_REPLIT
    # debug=True 면 코드가 바뀌면 다시 켜 주는 감시용 프로세스와 실제 서버 프로세스가 같이 뜬다.
    # 감시용 쪽에서는 미리 읽을 필요가 없어서, 실제 서버 쪽(WERKZEUG_RUN_MAIN)에서만 읽는다
    if not DEBUG or os.environ.get("WERKZEUG_RUN_MAIN") == "true":
        warm_up()
    # 내 PC 에서는 이 PC 에서만 열리게(127.0.0.1), Replit 에서는 바깥에서 접속할 수 있게(0.0.0.0) 연다
    app.run(host="0.0.0.0" if ON_REPLIT else "127.0.0.1", port=int(os.environ.get("PORT", 5000)), debug=DEBUG)
