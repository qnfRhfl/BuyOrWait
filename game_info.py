"""
살까말까 - 게임 하나의 자세한 정보 (app.py 가 가져다 쓴다)

카드의 '자세히 보기'를 눌렀을 때만 그 게임의 스팀 상세 정보(appdetails)를 받아 온다.
10만 개를 미리 크롤링하지 않아도 되고, 받아 온 정보는 info_cache.db 에 7일 동안 저장해서
같은 게임을 다시 열면 바로 보인다. (salkka.db 와 따로 둬야 게임 목록을 다시 읽지 않는다)

스팀에 연결되지 않거나 한국 상점에 정보가 없으면, salkka.db 에 이미 있는
출시일, 메타크리틱 점수, 한국어 지원 여부만 보여준다.

보여주는 것: 짧은 소개, 한국어(음성까지 되는지), 플레이 방식, 컨트롤러, 운영체제,
출시일, 개발·배급, 메타크리틱, 한국 게임물 등급, DLC·도전 과제·앱 내 구매·가족 공유
"""
import html
import json
import os
import re
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit, urlunsplit

import requests

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CACHE_PATH = os.path.join(BASE_DIR, "info_cache.db")

APPDETAILS = "https://store.steampowered.com/api/appdetails"
HEADERS = {"User-Agent": "Mozilla/5.0 (salkka capstone)"}
CACHE_DAYS = 7          # 받아 온 정보를 이 기간 동안 다시 쓰기
TIMEOUT = 8             # 스팀 응답을 기다리는 최대 시간(초)
ABOUT_MAX = 320         # 짧은 소개 최대 글자 수

KST = timezone(timedelta(hours=9))
_lock = threading.Lock()

# 스팀 분류(category) 번호 → 화면에 쓸 말. 순서대로 보여준다
PLAY_MODES = [
    (2, "싱글 플레이어"),
    (38, "온라인 협동"),
    (36, "온라인 PvP"),
    (39, "한 화면 같이 하기"),   # 스크린 공유 및 분할 협동
    (37, "한 화면 같이 하기"),   # 스크린 공유 및 분할 PvP
    (24, "한 화면 같이 하기"),   # 공유 및 분할 화면
    (27, "크로스 플랫폼"),
    (20, "MMO"),
]
CAT_MULTI = 1            # 멀티플레이어 (위의 자세한 분류가 없을 때만 씀)
CAT_CONTROLLER_FULL = 28
CAT_CONTROLLER_PART = 18
CAT_GAMEPAD = 60         # 게임패드 권장
CAT_IN_APP = 35          # 앱 내 구매
CAT_FAMILY = 62          # 가족 공유

# 한국 게임물 등급 (스팀 appdetails 의 ratings.kgrb.rating 값)
KR_RATINGS = {"all": "전체 이용가", "12": "12세 이용가", "15": "15세 이용가",
              "18": "청소년 이용불가", "19": "청소년 이용불가"}

NOTES = {
    "error": "스팀에 연결하지 못해서, 우리가 모아 둔 정보만 보여줘요. 잠시 뒤 다시 열면 받아 와요.",
    "not_found": "한국 스팀 상점이 이 게임의 자세한 정보를 주지 않아서, 우리가 모아 둔 정보만 보여줘요.",
}


def now_kst():
    return datetime.now(KST).replace(microsecond=0)


# ── 스팀에서 받아 오기 ───────────────────────────────
def trim(d):
    """appdetails 응답에서 쓰는 값만 남긴다 (긴 설명, 스크린샷, 사양 등은 버림)."""
    return {
        "short_description": d.get("short_description"),
        "supported_languages": d.get("supported_languages"),
        "categories": [c.get("id") for c in d.get("categories") or [] if isinstance(c, dict)],
        "controller_support": d.get("controller_support"),
        "platforms": d.get("platforms") or {},
        "developers": d.get("developers") or [],
        "publishers": d.get("publishers") or [],
        "release_date": d.get("release_date") or {},
        "metacritic": d.get("metacritic"),
        "kgrb": ((d.get("ratings") or {}).get("kgrb") or {}).get("rating"),
        "dlc_count": len(d.get("dlc") or []),
        "achievements": (d.get("achievements") or {}).get("total"),
    }


def fetch_appdetails(appid):
    """('ok', 정리한 정보) 또는 ('not_found', None). 연결 문제는 예외로 올린다."""
    r = requests.get(APPDETAILS, params={"appids": appid, "cc": "kr", "l": "korean"},
                     headers=HEADERS, timeout=TIMEOUT)
    r.raise_for_status()
    body = r.json()                 # 스팀이 막으면 HTML 이 와서 여기서 ValueError
    if not isinstance(body, dict):  # 요청이 너무 많으면 null 이 오기도 한다
        raise ValueError("스팀이 빈 응답을 보냄")
    item = body.get(str(appid)) or {}
    if not item.get("success") or not isinstance(item.get("data"), dict):
        return "not_found", None
    return "ok", trim(item["data"])


def cache_conn():
    conn = sqlite3.connect(CACHE_PATH, timeout=30)
    conn.execute("""CREATE TABLE IF NOT EXISTS app_info (
        appid      INTEGER PRIMARY KEY,
        status     TEXT,      -- ok: 정보 있음, not_found: 한국 상점에 정보 없음
        data       TEXT,      -- trim() 결과 (JSON)
        fetched_at TEXT
    )""")
    return conn


def steam_info(appid):
    """(정리한 정보 또는 None, 못 쓴 이유). 이유: error, not_found"""
    with _lock:
        conn = cache_conn()
        try:
            row = conn.execute("SELECT status, data, fetched_at FROM app_info WHERE appid = ?",
                               (appid,)).fetchone()
            fresh = row and datetime.fromisoformat(row[2]) > now_kst() - timedelta(days=CACHE_DAYS)
            if not fresh:
                try:
                    status, data = fetch_appdetails(appid)
                except (requests.RequestException, ValueError) as e:
                    print(f"[스팀 정보] {appid} 받지 못함: {type(e).__name__} {e}")
                    if not row:
                        return None, "error"
                    # 예전에 받아 둔 정보가 있으면 기간이 지났어도 그걸 쓴다
                else:
                    text = json.dumps(data, ensure_ascii=False) if data else None
                    conn.execute("INSERT OR REPLACE INTO app_info VALUES (?,?,?,?)",
                                 (appid, status, text, now_kst().isoformat()))
                    conn.commit()
                    row = (status, text, None)
            if row[0] != "ok":
                return None, "not_found"
            return json.loads(row[1]), None
        finally:
            conn.close()


# ── 화면에 보낼 모양으로 정리 ────────────────────────
def korean_level(langs):
    """지원 언어 문자열에서 한국어 지원 정도: voice(음성까지), text(자막·메뉴), none(없음), None(모름)

    예) '영어<strong>*</strong>, 한국어<strong>*</strong>, ...<br><strong>*</strong>음성이 지원되는 언어'
    별표(*)가 붙은 언어는 음성까지 지원한다."""
    if not langs:
        return None
    main = re.split(r"<br\s*/?>", langs, maxsplit=1)[0]      # 뒤의 '*음성이 지원되는 언어' 설명 빼기
    for item in main.split(","):
        name = re.sub(r"<[^>]+>|\*", "", item).strip()
        if name in ("한국어", "Korean"):
            return "voice" if "*" in item else "text"
    return "none"


def clean_text(s, limit=ABOUT_MAX):
    """HTML 태그와 &amp; 같은 표기를 걷어 내고, 너무 길면 자른다."""
    if not s:
        return None
    s = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html.unescape(s))).strip()
    if len(s) > limit:
        s = s[:limit].rsplit(" ", 1)[0].rstrip(",.") + "…"
    return s or None


def strip_query(url):
    """메타크리틱 주소 뒤의 추적용 ?ftag=... 를 뗀다."""
    if not url:
        return None
    p = urlsplit(url)
    return urlunsplit((p.scheme, p.netloc, p.path, "", ""))


def unique(names):
    out = []
    for n in names:
        n = (n or "").strip()
        if n and n not in out:
            out.append(n)
    return out


def from_steam(d):
    cats = set(d.get("categories") or [])
    modes = unique([label for cid, label in PLAY_MODES if cid in cats])
    if not modes and CAT_MULTI in cats:
        modes = ["멀티플레이어"]

    if CAT_CONTROLLER_FULL in cats or d.get("controller_support") == "full":
        controller = "full"
    elif CAT_CONTROLLER_PART in cats or d.get("controller_support") == "partial":
        controller = "partial"
    else:
        controller = None

    plat = d.get("platforms") or {}
    platforms = [name for key, name in (("windows", "Windows"), ("mac", "macOS"), ("linux", "Linux"))
                 if plat.get(key)]

    rel = d.get("release_date") or {}
    mc = d.get("metacritic") or {}
    return {
        "about": clean_text(d.get("short_description")),
        "korean": korean_level(d.get("supported_languages")),
        "modes": modes,
        "controller": controller,
        "gamepad_recommended": CAT_GAMEPAD in cats,
        "platforms": platforms,
        "developers": unique(d.get("developers") or []),
        "publishers": unique(d.get("publishers") or []),
        "release": {"date": rel.get("date") or "", "coming_soon": bool(rel.get("coming_soon"))}
                   if rel.get("date") else None,
        "metacritic": {"score": mc["score"], "url": strip_query(mc.get("url"))} if mc.get("score") else None,
        "kr_rating": KR_RATINGS.get(str(d.get("kgrb") or "").lower()),
        "dlc": d.get("dlc_count") or 0,
        "achievements": d.get("achievements") or 0,
        "in_app_purchase": CAT_IN_APP in cats,
        "family_sharing": CAT_FAMILY in cats,
    }


def from_game(game):
    """스팀에서 못 받았을 때: salkka.db 에 있는 값만으로 채운다."""
    return {
        "about": None,
        "korean": "text" if game.get("korean_support") else "none",
        "modes": [], "controller": None, "gamepad_recommended": False, "platforms": [],
        "developers": [], "publishers": [],
        "release": {"date": game["release_date"], "coming_soon": False} if game.get("release_date") else None,
        "metacritic": {"score": game["metacritic"], "url": None} if game.get("metacritic") is not None else None,
        "kr_rating": None, "dlc": 0, "achievements": 0,
        "in_app_purchase": False, "family_sharing": False,
    }


def build_info(appid, game):
    data, why = steam_info(appid)
    info = from_steam(data) if data else from_game(game)
    info.update({
        "appid": appid,
        "source": "steam" if data else "db",
        "note": NOTES.get(why) if not data else None,
        "store_url": f"https://store.steampowered.com/app/{appid}/",
    })
    return info
