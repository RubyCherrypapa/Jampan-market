"""
좌판장터 (Jampan Market) API
────────────────────────────────────────────────────────────
리니지·데카론 개인상점(좌판) 스타일 링크 마켓의 백엔드.

 · FastAPI + SQLite (표준 라이브러리 sqlite3)
 · 토큰 기반 인증 (Bearer, DB에는 sha256 해시만 저장)
 · 비밀번호는 hashlib.pbkdf2_hmac(sha256) 로 해시
 · 스토어 링크는 http/https 공개 도메인이면 통과 (주요 쇼핑몰·카페24·아임웹·개인 자사몰)
   — localhost·사설 IP·단축 URL·형식 오류는 차단
 · 신고 누적 3건이면 자동 숨김, ADMIN_PIN 으로 관리자 처리

공개 주소 예)  https://<domain>/market-api/api/stalls
(Caddy 의 handle_path /market-api/* 가 접두사를 떼고 이 앱으로 넘깁니다.)
"""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import threading
import time
from collections import deque
from contextlib import asynccontextmanager, contextmanager
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote, urlparse
from urllib.request import Request, urlopen

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request as FastAPIRequest, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

APP_VERSION = "1.0.10"

# ────────────────────────────────────────────────────────────
# 설정 (환경변수)
# ────────────────────────────────────────────────────────────
BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def _env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip()


DB_PATH = _env("JAMPAN_DB", os.path.join(BASE_DIR, "jampan.db"))
CORS_ORIGINS = [
    o.strip()
    for o in _env(
        "JAMPAN_CORS_ORIGINS",
        "https://rubycherrypapa.github.io,http://localhost:8080,http://127.0.0.1:8080,http://localhost:3000",
    ).split(",")
    if o.strip()
]
NTS_API_KEY = _env("NTS_API_KEY")
ADMIN_PIN = _env("ADMIN_PIN")
# 방문통계 IP 해시 솔트 — 원문 IP 는 저장하지 않습니다. 값을 바꾸면 누적 UV 가 새로 쌓입니다.
VISIT_SALT = _env("JAMPAN_VISIT_SALT", "jampan-visit-v1")
VISIT_STATS_DAYS = int(_env("VISIT_STATS_DAYS", "14") or 14)
SEED_ENABLED = _env("JAMPAN_SEED", "1") not in ("0", "false", "no")
REPORT_HIDE_THRESHOLD = int(_env("REPORT_HIDE_THRESHOLD", "3") or 3)
# 계정당 좌판 등록 상한 (기본 3개). 이 값은 '새 좌판 등록'에만 적용됩니다.
# 이미 상한을 넘겨 등록된 좌판(예: 예전 30개 상한 시절 25개)은 그대로 두고,
# 조회·수정·삭제는 막지 않습니다(수정해도 개수는 늘지 않음).
MAX_STALLS_PER_USER = int(_env("MAX_STALLS_PER_USER", "3") or 3)
TOKEN_DAYS = int(_env("TOKEN_DAYS", "30") or 30)

# ── 스토어 링크 도메인 정책 ──────────────────────────────────
# 화이트리스트는 없앴습니다. http/https 로 열리는 '정상 공개 도메인'이면
# 스마트스토어·쿠팡 같은 주요 몰, 카페24·아임웹 같은 호스팅 몰, 개인 자사몰 도메인까지
# 모두 가입·좌판 등록을 통과합니다. 대신 아래 주소는 계속 막습니다.
#   · localhost · 127.0.0.1 · ::1 · 사설/링크로컬 IP · IP 주소 그대로
#   · .local · .internal · .lan 같은 내부망 이름, .test · .invalid · .example 같은 예약 TLD
#   · 단축 URL (리다이렉트로 실제 목적지를 숨기는 주소)
#   · 포트가 붙은 주소, http(s) 아닌 스킴, 점이 없는 등 형식이 깨진 주소

# 주요 쇼핑몰 이름표 — platform_name() 과 '등록 가능한 링크' 안내(/api/meta 의 allowed_domains).
# 더 이상 제한 목록이 아닙니다.
KNOWN_SHOPPING_DOMAINS = [
    # 네이버
    "smartstore.naver.com",
    "brand.naver.com",
    "shopping.naver.com",
    "naver.me",
    # 쿠팡
    "coupang.com",
    "link.coupang.com",
    # 오픈마켓 / 종합몰
    "11st.co.kr",
    "gmarket.co.kr",
    "auction.co.kr",
    "ssg.com",
    "emart.ssg.com",
    "lotteon.com",
    "lotte.com",
    "hmall.com",
    "interpark.com",
    # 디자인/패션 플랫폼
    "idus.com",
    "zigzag.kr",
    "ably.com",
    "brandi.co.kr",
    "musinsa.com",
    "29cm.co.kr",
    "kream.co.kr",
    "ohou.se",
    # 식품/생활
    "kurly.com",
    "oliveyoung.co.kr",
    "daangn.com",
    # 카카오 선물하기
    "kakao.com",
    "gift.kakao.com",
]

# 단축 URL 서비스 — 실제 목적지를 숨길 수 있어 계속 차단합니다. (naver.me 는 네이버 스토어 공식 링크라 예외)
SHORTENER_DOMAINS = [
    "bit.ly",
    "bitly.com",
    "t.co",
    "goo.gl",
    "is.gd",
    "v.gd",
    "ow.ly",
    "buff.ly",
    "tinyurl.com",
    "cutt.ly",
    "rebrand.ly",
    "shorturl.at",
    "han.gl",
    "buly.kr",
    "me2.do",
    "url.kr",
    "vo.la",
]

# 내부망·예약 이름 — 도메인 끝(suffix)으로 비교합니다.
BLOCKED_HOST_SUFFIXES = [
    "localhost",
    "local",
    "localdomain",
    "internal",
    "lan",
    "home.arpa",
    "test",
    "invalid",
    "example",
]

# 관리자가 나중에 특정 도메인을 막고 싶을 때: .env 의 JAMPAN_BLOCKED_DOMAINS (쉼표 구분)
EXTRA_BLOCKED_DOMAINS = [
    d.strip().lower().lstrip(".")
    for d in _env("JAMPAN_BLOCKED_DOMAINS").split(",")
    if d.strip()
]
BLOCKED_DOMAINS = sorted(set(SHORTENER_DOMAINS) | set(EXTRA_BLOCKED_DOMAINS))

# 안내용 주요 쇼핑몰 목록 (예전 이름 유지 — 화이트리스트가 아닙니다)
DEFAULT_ALLOWED_DOMAINS = list(KNOWN_SHOPPING_DOMAINS)

ALLOWED_DOMAINS = [d.strip().lower().lstrip(".") for d in DEFAULT_ALLOWED_DOMAINS if d.strip()]

# ────────────────────────────────────────────────────────────
# 카테고리
# ────────────────────────────────────────────────────────────
CATEGORIES: List[Dict[str, str]] = [
    {"id": "camping", "label": "캠핑/아웃도어", "emoji": "⛺"},
    {"id": "craft", "label": "공방/수제", "emoji": "🪵"},
    {"id": "living", "label": "생활/방한", "emoji": "🧣"},
    {"id": "sports", "label": "스포츠/레저", "emoji": "🎣"},
    {"id": "food", "label": "식품/간식", "emoji": "🍱"},
    {"id": "fashion", "label": "패션/의류", "emoji": "👕"},
    {"id": "beauty", "label": "뷰티/화장품", "emoji": "💄"},
    {"id": "digital", "label": "디지털/가전", "emoji": "🔌"},
    {"id": "kids", "label": "유아/아동", "emoji": "🧸"},
    {"id": "pet", "label": "반려동물", "emoji": "🐾"},
    {"id": "hobby", "label": "도서/취미", "emoji": "🎨"},
    {"id": "etc", "label": "기타", "emoji": "📦"},
]
CATEGORY_IDS = {c["id"] for c in CATEGORIES}
CATEGORY_LABELS = {c["id"]: c["label"] for c in CATEGORIES}

# 링크/문구에서 카테고리를 자동 추천할 때 쓰는 키워드
CATEGORY_KEYWORDS: List[Tuple[str, List[str]]] = [
    ("camping", ["캠핑", "차박", "화로", "그리들", "버너", "텐트", "랜턴", "코펠", "방풍", "가스", "워머", "릴", "낚시"]),
    ("craft", ["공방", "수제", "가죽", "앞치마", "원목", "도자기", "핸드메이드", "각인", "자수"]),
    ("living", ["방한", "커튼", "문풍지", "귀마개", "토시", "러그", "이불", "담요", "주방", "수납", "욕실", "세제"]),
    ("sports", ["고글", "자전거", "등산", "헬스", "요가", "운동", "골프", "구기", "스포츠"]),
    ("food", ["식품", "간식", "닭갈비", "과일", "커피", "차", "김치", "정육", "수산", "건강식"]),
    ("fashion", ["의류", "원피스", "티셔츠", "바지", "아우터", "패딩", "신발", "가방", "액세서리"]),
    ("beauty", ["화장품", "스킨", "로션", "세럼", "쿠션", "향수", "뷰티"]),
    ("digital", ["가전", "충전", "케이블", "이어폰", "키보드", "모니터", "스마트"]),
    ("kids", ["아동", "유아", "키즈", "백팩", "장난감", "젖병", "기저귀"]),
    ("pet", ["반려", "강아지", "고양이", "펫", "사료", "배변"]),
    ("hobby", ["도서", "책", "그림", "미술", "악기", "보드게임", "취미"]),
]


def suggest_category(text: str) -> str:
    low = (text or "").lower()
    for cat, words in CATEGORY_KEYWORDS:
        for w in words:
            if w in low:
                return cat
    return "etc"


# ────────────────────────────────────────────────────────────
# 유틸
# ────────────────────────────────────────────────────────────
def now_utc() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def iso(d: dt.datetime) -> str:
    return d.astimezone(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


KST = dt.timezone(dt.timedelta(hours=9))


def kst_today_start_utc() -> str:
    today = dt.datetime.now(KST).date()
    start = dt.datetime(today.year, today.month, today.day, tzinfo=KST)
    return iso(start)


def kst_date_str(offset_days: int = 0) -> str:
    """KST(UTC+9) 기준 날짜 문자열 YYYY-MM-DD. offset_days=-1 이면 어제."""
    return (dt.datetime.now(KST).date() + dt.timedelta(days=offset_days)).isoformat()


def visit_ip_hash(ip: str, visit_date: str) -> str:
    """IP 원문을 남기지 않도록 날짜+솔트로 단방향 해시. 날짜가 달라지면 같은 IP 도 다른 값."""
    raw = f"{VISIT_SALT}|{visit_date}|{(ip or '').strip()}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def normalize_phone(raw: str) -> str:
    digits = re.sub(r"\D", "", raw or "")
    if digits.startswith("82") and len(digits) > 10:
        digits = "0" + digits[2:]
    return digits


def normalize_biz_no(raw: str) -> str:
    return re.sub(r"\D", "", raw or "")


def biz_checksum_ok(biz_no: str) -> bool:
    """국세청 사업자등록번호 10자리 체크섬."""
    if not re.fullmatch(r"\d{10}", biz_no or ""):
        return False
    weights = [1, 3, 7, 1, 3, 7, 1, 3, 5]
    total = sum(int(biz_no[i]) * weights[i] for i in range(9))
    total += (int(biz_no[8]) * 5) // 10
    check = (10 - (total % 10)) % 10
    return check == int(biz_no[9])


def hash_password(password: str, salt: Optional[bytes] = None) -> str:
    salt = salt or secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 260_000)
    return "pbkdf2_sha256$260000${}${}".format(salt.hex(), dk.hex())


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, iters, salt_hex, hash_hex = (stored or "").split("$")
        if algo != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), int(iters))
        return hmac.compare_digest(dk.hex(), hash_hex)
    except Exception:
        return False


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_IPV4_RE = re.compile(r"^\d{1,3}(?:\.\d{1,3}){3}$")


def normalize_host(host: str) -> str:
    """소문자·끝점 제거·IDN(한글 도메인)을 punycode 로. 형식이 깨졌으면 ''."""
    h = (host or "").strip().lower().rstrip(".")
    if not h:
        return ""
    if any(ord(ch) > 127 for ch in h):
        try:
            h = h.encode("idna").decode("ascii")
        except Exception:
            return ""
    return h


def _suffix_hit(host: str, suffixes: List[str]) -> bool:
    return any(host == s or host.endswith("." + s) for s in suffixes)


def host_blocked_reason(host: str) -> str:
    """등록하면 안 되는 호스트면 사유 문구, 괜찮으면 ''. (빈 문자열 = 통과)"""
    h = normalize_host(host)
    if not h:
        return "올바른 스토어 주소가 아닙니다."
    # IPv6 리터럴([::1] 등) 과 IP 주소 그대로 — 자사몰 주소는 도메인으로 받습니다
    if ":" in h or h.startswith("["):
        return "IP 주소로 된 링크는 등록할 수 없습니다. 도메인 주소를 넣어 주세요."
    if _IPV4_RE.match(h):
        return "IP 주소로 된 링크는 등록할 수 없습니다. 도메인 주소를 넣어 주세요."
    if _suffix_hit(h, BLOCKED_HOST_SUFFIXES):
        return "localhost·내부망 주소는 등록할 수 없습니다."
    if "." not in h:
        return "도메인 형식이 아닙니다. (예: 내스토어.cafe24.com)"
    if len(h) > 253:
        return "도메인이 너무 깁니다."
    labels = h.split(".")
    if any(not _LABEL_RE.match(lbl) for lbl in labels):
        return "도메인 형식이 올바르지 않습니다."
    tld = labels[-1]
    if not (tld.startswith("xn--") or re.fullmatch(r"[a-z]{2,24}", tld)):
        return "도메인 형식이 올바르지 않습니다."
    if _suffix_hit(h, BLOCKED_DOMAINS):
        return "단축 URL 은 등록할 수 없습니다. 실제 스토어 주소를 넣어 주세요."
    return ""


def validate_store_url(raw: str) -> Tuple[str, str]:
    """(정규화된 URL, 플랫폼 이름) 을 돌려주고, 규칙에 어긋나면 HTTPException.

    화이트리스트 없이 http/https 공개 도메인은 모두 통과합니다.
    막는 것: localhost·사설/링크로컬 IP·IP 리터럴, 내부망/예약 이름, 단축 URL,
    포트가 붙은 주소, http(s) 아닌 스킴, 형식이 깨진 주소.
    """
    url = (raw or "").strip()
    if not url:
        raise HTTPException(status_code=400, detail="스토어 링크를 입력해 주세요.")
    if len(url) > 500:
        raise HTTPException(status_code=400, detail="링크가 너무 깁니다. (500자 이하)")
    # 스킴이 없을 때만 https:// 를 붙입니다. javascript:·data: 같은 스킴은 그대로 두고 아래에서 막습니다.
    if not re.match(r"^[a-z][a-z0-9+.-]*:", url, re.I):
        url = "https://" + url.lstrip("/")
    if " " in url or any(ch in url for ch in "\t\r\n<>\"'\\"):
        raise HTTPException(status_code=400, detail="링크에 공백이나 사용할 수 없는 문자가 있습니다.")
    try:
        parsed = urlparse(url)
        port = parsed.port  # 잘못된 포트면 ValueError
    except ValueError:
        raise HTTPException(status_code=400, detail="링크 형식이 올바르지 않습니다.")
    if (parsed.scheme or "").lower() not in ("http", "https"):
        raise HTTPException(status_code=400, detail="http:// 또는 https:// 링크만 등록할 수 있습니다.")
    if not parsed.netloc or parsed.username or parsed.password:
        raise HTTPException(status_code=400, detail="올바른 스토어 주소가 아닙니다.")
    if port is not None:
        raise HTTPException(status_code=400, detail="포트 번호가 붙은 주소는 등록할 수 없습니다.")
    host = parsed.hostname or ""
    reason = host_blocked_reason(host)
    if reason:
        shown = normalize_host(host) or url
        raise HTTPException(status_code=400, detail=f"'{shown}' — {reason}")
    return url, platform_name(host)


def platform_name(host: str) -> str:
    """주요 쇼핑몰은 이름표를, 카페24·아임웹은 플랫폼명을, 그 밖의 도메인은 '자사몰'."""
    h = normalize_host(host)
    table = [
        ("smartstore.naver.com", "스마트스토어"),
        ("brand.naver.com", "브랜드스토어"),
        ("shopping.naver.com", "네이버쇼핑"),
        ("naver.me", "네이버 링크"),
        ("coupang.com", "쿠팡"),
        ("11st.co.kr", "11번가"),
        ("gmarket.co.kr", "G마켓"),
        ("auction.co.kr", "옥션"),
        ("ssg.com", "SSG"),
        ("lotteon.com", "롯데온"),
        ("lotte.com", "롯데백화점"),
        ("hmall.com", "현대H몰"),
        ("interpark.com", "인터파크"),
        ("idus.com", "아이디어스"),
        ("zigzag.kr", "지그재그"),
        ("ably.com", "에이블리"),
        ("brandi.co.kr", "브랜디"),
        ("musinsa.com", "무신사"),
        ("29cm.co.kr", "29CM"),
        ("kream.co.kr", "KREAM"),
        ("ohou.se", "오늘의집"),
        ("kurly.com", "마켓컬리"),
        ("oliveyoung.co.kr", "올리브영"),
        ("daangn.com", "당근"),
        ("kakao.com", "카카오쇼핑"),
        # 쇼핑몰 호스팅
        ("cafe24.com", "카페24"),
        ("imweb.me", "아임웹"),
    ]
    for d, name in table:
        if h == d or h.endswith("." + d):
            return name
    return "자사몰"


_rl_lock = threading.Lock()
_rl_buckets: Dict[str, deque] = {}


def rate_limit(key: str, limit: int, window: float) -> bool:
    """True 면 허용. 초과하면 False."""
    now = time.time()
    with _rl_lock:
        dq = _rl_buckets.setdefault(key, deque())
        while dq and now - dq[0] > window:
            dq.popleft()
        if len(dq) >= limit:
            return False
        dq.append(now)
        return True


def client_ip(request: FastAPIRequest) -> str:
    fwd = request.headers.get("x-forwarded-for") or ""
    if fwd:
        return fwd.split(",")[0].strip()[:64]
    return (request.client.host if request.client else "unknown") or "unknown"


# ────────────────────────────────────────────────────────────
# 국세청 사업자 상태조회
# ────────────────────────────────────────────────────────────
def nts_lookup(biz_no: str) -> Tuple[str, str]:
    """(biz_status, 설명) — verified / closed / format_ok / unverified"""
    if not NTS_API_KEY:
        return ("format_ok", "사업자번호 형식검증 완료 (국세청 API 키 연동 대기)")
    try:
        url = (
            "https://api.odcloud.kr/api/nts-businessman/v1/status"
            f"?serviceKey={quote(NTS_API_KEY)}&returnType=JSON"
        )
        payload = json.dumps({"b_no": [biz_no]}).encode("utf-8")
        req = Request(
            url,
            data=payload,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
        )
        with urlopen(req, timeout=6) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        rows = data.get("data") or []
        if not rows:
            return ("unverified", "국세청 조회 결과가 없습니다.")
        row = rows[0]
        code = str(row.get("b_stt_cd") or "")
        label = row.get("b_stt") or ""
        if code == "01":
            return ("verified", label or "계속사업자")
        if code in ("02", "03"):
            return ("closed", label or "휴·폐업 사업자")
        return ("unverified", label or "국세청 확인 불가")
    except Exception as exc:  # 네트워크/키 오류 — 가입을 막지는 않음
        return ("format_ok", f"국세청 API 일시 응답 없음({type(exc).__name__}) · 형식검증으로 접수")


# ────────────────────────────────────────────────────────────
# DB
# ────────────────────────────────────────────────────────────
SCHEMA = """
create table if not exists users (
    id            integer primary key autoincrement,
    kind          text not null check (kind in ('business','personal','system')),
    name          text not null,
    biz_no        text,
    phone         text,
    pw_hash       text,
    biz_status    text,
    biz_detail    text,
    created_at    text not null
);
create unique index if not exists ux_users_biz on users(biz_no) where biz_no is not null;
create unique index if not exists ux_users_phone on users(phone) where phone is not null;

create table if not exists stalls (
    id          integer primary key autoincrement,
    user_id     integer not null references users(id) on delete cascade,
    category    text not null,
    shout       text not null,
    url         text not null,
    platform    text,
    clicks      integer not null default 0,
    hidden      integer not null default 0,
    created_at  text not null,
    updated_at  text not null
);
create index if not exists ix_stalls_cat on stalls(category, hidden, id);

create table if not exists tokens (
    token_hash  text primary key,
    user_id     integer not null references users(id) on delete cascade,
    created_at  text not null,
    expires_at  text not null
);
create index if not exists ix_tokens_user on tokens(user_id);

create table if not exists reports (
    id            integer primary key autoincrement,
    stall_id      integer not null references stalls(id) on delete cascade,
    reason        text not null,
    detail        text,
    reporter_id   integer references users(id) on delete set null,
    reporter_ip   text,
    status        text not null default 'open',
    created_at    text not null,
    handled_at    text
);
create index if not exists ix_reports_stall on reports(stall_id, status);
create index if not exists ix_reports_status on reports(status, id);

create table if not exists notices (
    id          integer primary key autoincrement,
    title       text not null,
    body        text not null,
    target      text not null default 'seller' check (target in ('seller','all')),
    active      integer not null default 1,
    created_at  text not null,
    updated_at  text not null
);
create index if not exists ix_notices_visible on notices(active, target, id);

-- 관리자 → 개별 사업자 쪽지 (read_at 이 NULL 이면 미읽음)
create table if not exists seller_messages (
    id          integer primary key autoincrement,
    user_id     integer not null references users(id) on delete cascade,
    title       text not null,
    body        text not null,
    created_at  text not null,
    read_at     text
);
create index if not exists ix_seller_messages_user on seller_messages(user_id, id);
create index if not exists ix_seller_messages_unread on seller_messages(user_id, read_at);

create table if not exists meta (
    key   text primary key,
    value text
);

-- 일방문량: 날짜별·IP해시별 방문 횟수 (원문 IP 는 저장하지 않음)
create table if not exists daily_visits (
    visit_date    text not null,
    ip_hash       text not null,
    hits          integer not null default 1,
    first_seen_at text not null,
    last_seen_at  text not null,
    primary key (visit_date, ip_hash)
);
create index if not exists ix_visits_date on daily_visits(visit_date);
"""


@contextmanager
def db():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("pragma foreign_keys = on")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    folder = os.path.dirname(DB_PATH)
    if folder:
        os.makedirs(folder, exist_ok=True)
    with db() as conn:
        conn.execute("pragma journal_mode = wal")
        conn.executescript(SCHEMA)


# ────────────────────────────────────────────────────────────
# 초기 시드 (DB 가 비어 있을 때만)
# ────────────────────────────────────────────────────────────
SEED_SHOP = "RCJ 루체파파"
SEED_STALLS = [
    ("craft", "충주 수제 캥거루 가죽 부탄가스 워머, 감성 캠핑 소품 13,900원", "https://smartstore.naver.com/rubycherrypapa/products/13895626283"),
    ("camping", "뉴질랜드 리얼 양털 러그 90x90 — 겨울 캠핑 감성 49,000원", "https://smartstore.naver.com/rubycherrypapa/products/13895614242"),
    ("craft", "충주 가죽공방 수제 소가죽 앞치마, 이니셜 각인 가능", "https://smartstore.naver.com/rubycherrypapa/products/13895634018"),
    ("sports", "방한 자전거·러닝 스포츠 고글 1+1 특가 11,900원", "https://smartstore.naver.com/rubycherrypapa/products/13762100339"),
    ("camping", "스텐 캠핑컵 4P 세트 + 파우치, 당일 출고", "https://smartstore.naver.com/rubycherrypapa/products/13762083723"),
    ("living", "현관 자석 방풍커튼 90x210, 외풍 꽉 잡는 겨울 필수품", "https://smartstore.naver.com/rubycherrypapa/products/13891490231"),
]


def seed_if_empty() -> None:
    if not SEED_ENABLED:
        return
    with db() as conn:
        done = conn.execute("select value from meta where key='seeded'").fetchone()
        if done:
            return
        count = conn.execute("select count(*) c from stalls").fetchone()["c"]
        if count:
            conn.execute("insert or replace into meta(key,value) values('seeded',?)", (iso(now_utc()),))
            return
        ts = iso(now_utc())
        cur = conn.execute(
            "insert into users(kind,name,biz_status,biz_detail,created_at) values('system',?,?,?,?)",
            (SEED_SHOP, "seed", "운영자 예시 좌판", ts),
        )
        uid = cur.lastrowid
        for cat, shout, url in SEED_STALLS:
            host = urlparse(url).hostname or ""
            conn.execute(
                "insert into stalls(user_id,category,shout,url,platform,created_at,updated_at)"
                " values(?,?,?,?,?,?,?)",
                (uid, cat, shout, url, platform_name(host), ts, ts),
            )
        conn.execute("insert or replace into meta(key,value) values('seeded',?)", (ts,))


# ────────────────────────────────────────────────────────────
# 스키마 모델
# ────────────────────────────────────────────────────────────
class RegisterIn(BaseModel):
    kind: str = Field(pattern="^(business|personal)$")
    shop_name: Optional[str] = None
    biz_no: Optional[str] = None
    phone: Optional[str] = None
    password: str


class LoginIn(BaseModel):
    kind: str = Field(pattern="^(business|personal)$")
    biz_no: Optional[str] = None
    phone: Optional[str] = None
    password: str


class PasswordIn(BaseModel):
    current_password: str
    new_password: str


class StallIn(BaseModel):
    category: Optional[str] = None
    shout: str
    url: str


class ReportIn(BaseModel):
    reason: str = Field(pattern="^(scam|spam|illegal|other)$")
    detail: Optional[str] = None


class BizCheckIn(BaseModel):
    biz_no: str


class NoticeIn(BaseModel):
    title: str
    body: str
    target: str = "seller"
    active: bool = True


class NoticePatchIn(BaseModel):
    title: Optional[str] = None
    body: Optional[str] = None
    target: Optional[str] = None
    active: Optional[bool] = None


class AdminMessageIn(BaseModel):
    user_id: int
    title: str
    body: str


# ────────────────────────────────────────────────────────────
# 앱
# ────────────────────────────────────────────────────────────
@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    seed_if_empty()
    yield


app = FastAPI(
    title="좌판장터 API",
    version=APP_VERSION,
    lifespan=lifespan,
    docs_url="/api/docs",
    openapi_url="/api/openapi.json",
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Admin-Pin"],
    max_age=86400,
)


# uvicorn 말고 직접 import 해서 쓰는 경우(테스트 등)에도 테이블이 있도록 한 번 더 보장
init_db()


def row_user(r: sqlite3.Row) -> Dict[str, Any]:
    return {
        "id": r["id"],
        "kind": r["kind"],
        "name": r["name"],
        "biz_no": r["biz_no"],
        "phone_masked": mask_phone(r["phone"]),
        "biz_status": r["biz_status"],
        "biz_detail": r["biz_detail"],
        "created_at": r["created_at"],
    }


def mask_phone(phone: Optional[str]) -> Optional[str]:
    if not phone or len(phone) < 10:
        return phone
    return phone[:3] + "-****-" + phone[-4:]


def current_user_optional(
    authorization: Optional[str] = Header(default=None),
) -> Optional[Dict[str, Any]]:
    if not authorization or not authorization.lower().startswith("bearer "):
        return None
    token = authorization.split(" ", 1)[1].strip()
    if not token:
        return None
    with db() as conn:
        row = conn.execute(
            "select u.* from tokens t join users u on u.id = t.user_id"
            " where t.token_hash=? and t.expires_at > ?",
            (token_hash(token), iso(now_utc())),
        ).fetchone()
    return dict(row) if row else None


def require_user(user: Optional[Dict[str, Any]] = Depends(current_user_optional)) -> Dict[str, Any]:
    if not user:
        raise HTTPException(status_code=401, detail="로그인이 필요합니다.")
    return user


def require_business(user: Dict[str, Any] = Depends(require_user)) -> Dict[str, Any]:
    if user["kind"] != "business":
        raise HTTPException(status_code=403, detail="사업자 회원만 좌판을 올릴 수 있습니다.")
    return user


def issue_token(conn: sqlite3.Connection, user_id: int) -> str:
    token = secrets.token_urlsafe(32)
    ts = now_utc()
    conn.execute(
        "insert into tokens(token_hash,user_id,created_at,expires_at) values(?,?,?,?)",
        (token_hash(token), user_id, iso(ts), iso(ts + dt.timedelta(days=TOKEN_DAYS))),
    )
    conn.execute("delete from tokens where expires_at <= ?", (iso(ts),))
    return token


def bad(msg: str, code: int = 400) -> HTTPException:
    return HTTPException(status_code=code, detail=msg)


# ────────────────────────────────────────────────────────────
# 기본 / 메타
# ────────────────────────────────────────────────────────────
@app.get("/health")
@app.get("/api/health")
def health() -> Dict[str, Any]:
    stalls = businesses = 0
    try:
        with db() as conn:
            stalls = conn.execute("select count(*) c from stalls where hidden=0").fetchone()["c"]
            businesses = conn.execute("select count(*) c from users where kind='business'").fetchone()["c"]
    except Exception:
        pass
    return {
        "ok": True,
        "app": "jampan-market",
        "version": APP_VERSION,
        "nts": "on" if NTS_API_KEY else "off",
        "admin": "on" if ADMIN_PIN else "off",
        "stalls": stalls,
        "businesses": businesses,
    }


@app.get("/")
@app.get("/api")
def root() -> Dict[str, Any]:
    return {"app": "좌판장터 API", "version": APP_VERSION, "docs": "/api/docs"}


@app.get("/api/meta")
def meta() -> Dict[str, Any]:
    counts = {c["id"]: 0 for c in CATEGORIES}
    with db() as conn:
        rows = conn.execute(
            "select category, count(*) c from stalls where hidden=0 group by category"
        ).fetchall()
    for r in rows:
        counts[r["category"]] = r["c"]
    return {
        "categories": [{**c, "count": counts.get(c["id"], 0)} for c in CATEGORIES],
        # 주요 쇼핑몰 목록(안내용) — 이제 제한 목록이 아닙니다. 공개 도메인 자사몰도 등록됩니다.
        "allowed_domains": ALLOWED_DOMAINS,
        "blocked_domains": BLOCKED_DOMAINS,
        "domain_policy": {
            "public_domains_allowed": True,
            "hosting_platforms": ["카페24", "아임웹", "자사몰"],
            "blocked": ["localhost", "사설 IP", "내부망 이름", "단축 URL", "포트 포함 주소", "형식 오류"],
        },
        "report_reasons": [
            {"id": "scam", "label": "사기·먹튀 의심"},
            {"id": "spam", "label": "스팸·광고 도배"},
            {"id": "illegal", "label": "불법·부적절 링크"},
            {"id": "other", "label": "기타"},
        ],
        "report_hide_threshold": REPORT_HIDE_THRESHOLD,
        "max_stalls_per_user": MAX_STALLS_PER_USER,
    }


@app.get("/api/stats")
def stats() -> Dict[str, Any]:
    today = kst_today_start_utc()
    with db() as conn:
        total = conn.execute("select count(*) c from stalls where hidden=0").fetchone()["c"]
        biz = conn.execute("select count(*) c from users where kind='business'").fetchone()["c"]
        new_today = conn.execute(
            "select count(*) c from stalls where hidden=0 and created_at >= ?", (today,)
        ).fetchone()["c"]
        clicks = conn.execute("select coalesce(sum(clicks),0) c from stalls where hidden=0").fetchone()["c"]
    return {"stalls": total, "businesses": biz, "new_today": new_today, "clicks": clicks}


# ────────────────────────────────────────────────────────────
# 방문 기록 (프론트 부팅 시 1회 조용한 호출)
# ────────────────────────────────────────────────────────────
@app.post("/api/visit")
def log_visit(request: FastAPIRequest) -> Dict[str, Any]:
    """오늘(KST) 일방문량을 1 증가. 공개 응답에 통계 수치는 넣지 않습니다."""
    day = kst_date_str()
    ip_h = visit_ip_hash(client_ip(request), day)
    ts = iso(now_utc())
    try:
        with db() as conn:
            conn.execute(
                "insert into daily_visits(visit_date,ip_hash,hits,first_seen_at,last_seen_at)"
                " values(?,?,1,?,?)"
                " on conflict(visit_date,ip_hash) do update set"
                " hits = hits + 1, last_seen_at = excluded.last_seen_at",
                (day, ip_h, ts, ts),
            )
    except Exception:
        # 통계 때문에 화면이 막히면 안 됩니다 — 조용히 실패
        return {"ok": False}
    return {"ok": True}


# ────────────────────────────────────────────────────────────
# 사업자번호 검증
# ────────────────────────────────────────────────────────────
@app.post("/api/biz/check")
def biz_check(body: BizCheckIn, request: FastAPIRequest) -> Dict[str, Any]:
    if not rate_limit(f"bizcheck:{client_ip(request)}", 30, 300):
        raise bad("요청이 너무 많습니다. 잠시 후 다시 시도해 주세요.", 429)
    biz_no = normalize_biz_no(body.biz_no)
    if not re.fullmatch(r"\d{10}", biz_no):
        return {"ok": False, "status": "invalid", "detail": "사업자등록번호는 숫자 10자리입니다."}
    if not biz_checksum_ok(biz_no):
        return {"ok": False, "status": "invalid", "detail": "사업자등록번호 체크섬이 맞지 않습니다. 다시 확인해 주세요."}
    status, detail = nts_lookup(biz_no)
    return {"ok": status != "closed", "status": status, "detail": detail}


# ────────────────────────────────────────────────────────────
# 인증
# ────────────────────────────────────────────────────────────
def _check_password_strength(pw: str) -> None:
    if not pw or len(pw) < 6:
        raise bad("비밀번호는 6자 이상으로 정해 주세요.")
    if len(pw) > 128:
        raise bad("비밀번호가 너무 깁니다. (128자 이하)")


@app.post("/api/auth/register")
def register(body: RegisterIn, request: FastAPIRequest) -> Dict[str, Any]:
    ip = client_ip(request)
    if not rate_limit(f"reg:{ip}", 10, 600):
        raise bad("가입 요청이 너무 많습니다. 잠시 후 다시 시도해 주세요.", 429)
    _check_password_strength(body.password)

    now = iso(now_utc())
    if body.kind == "business":
        shop_name = (body.shop_name or "").strip()
        if not (1 < len(shop_name) <= 40):
            raise bad("상호명을 2~40자로 입력해 주세요.")
        biz_no = normalize_biz_no(body.biz_no)
        if not re.fullmatch(r"\d{10}", biz_no):
            raise bad("사업자등록번호는 숫자 10자리입니다.")
        if not biz_checksum_ok(biz_no):
            raise bad("사업자등록번호가 올바르지 않습니다. 체크섬 검증에 실패했습니다.")
        status, detail = nts_lookup(biz_no)
        if status == "closed":
            raise bad(f"국세청 조회 결과 '{detail}' 상태입니다. 계속사업자만 가입할 수 있습니다.")
        with db() as conn:
            if conn.execute("select 1 from users where biz_no=?", (biz_no,)).fetchone():
                raise bad("이미 가입된 사업자등록번호입니다. 로그인해 주세요.", 409)
            cur = conn.execute(
                "insert into users(kind,name,biz_no,pw_hash,biz_status,biz_detail,created_at)"
                " values('business',?,?,?,?,?,?)",
                (shop_name, biz_no, hash_password(body.password), status, detail, now),
            )
            uid = cur.lastrowid
            token = issue_token(conn, uid)
            row = conn.execute("select * from users where id=?", (uid,)).fetchone()
    else:
        phone = normalize_phone(body.phone)
        if not re.fullmatch(r"01[016789]\d{7,8}", phone):
            raise bad("휴대폰 번호를 정확히 입력해 주세요. (예: 010-1234-5678)")
        name = (body.shop_name or "").strip() or ("손님" + phone[-4:])
        if len(name) > 20:
            raise bad("표시 이름은 20자 이하로 입력해 주세요.")
        with db() as conn:
            if conn.execute("select 1 from users where phone=?", (phone,)).fetchone():
                raise bad("이미 가입된 휴대폰 번호입니다. 로그인해 주세요.", 409)
            cur = conn.execute(
                "insert into users(kind,name,phone,pw_hash,created_at) values('personal',?,?,?,?)",
                (name, phone, hash_password(body.password), now),
            )
            uid = cur.lastrowid
            token = issue_token(conn, uid)
            row = conn.execute("select * from users where id=?", (uid,)).fetchone()

    return {"ok": True, "token": token, "user": row_user(row)}


@app.post("/api/auth/login")
def login(body: LoginIn, request: FastAPIRequest) -> Dict[str, Any]:
    ip = client_ip(request)
    if not rate_limit(f"login:{ip}", 20, 300):
        raise bad("로그인 시도가 너무 많습니다. 5분 뒤 다시 시도해 주세요.", 429)

    if body.kind == "business":
        ident = normalize_biz_no(body.biz_no)
        field, value, kind = "biz_no", ident, "business"
    else:
        ident = normalize_phone(body.phone)
        field, value, kind = "phone", ident, "personal"
    with db() as conn:
        row = conn.execute(
            f"select * from users where kind=? and {field}=?", (kind, value)
        ).fetchone()
        if not row or not verify_password(body.password, row["pw_hash"]):
            raise bad("번호 또는 비밀번호가 맞지 않습니다.", 401)
        token = issue_token(conn, row["id"])
    return {"ok": True, "token": token, "user": row_user(row)}


@app.get("/api/auth/me")
def me(user: Optional[Dict[str, Any]] = Depends(current_user_optional)) -> Dict[str, Any]:
    if not user:
        return {"ok": True, "user": None}
    return {"ok": True, "user": row_user(user)}


@app.post("/api/auth/logout")
def logout(
    authorization: Optional[str] = Header(default=None),
    user: Optional[Dict[str, Any]] = Depends(current_user_optional),
) -> Dict[str, Any]:
    if authorization and user:
        token = authorization.split(" ", 1)[1].strip()
        with db() as conn:
            conn.execute("delete from tokens where token_hash=?", (token_hash(token),))
    return {"ok": True}


@app.post("/api/auth/password")
def change_password(
    body: PasswordIn, user: Dict[str, Any] = Depends(require_user)
) -> Dict[str, Any]:
    _check_password_strength(body.new_password)
    with db() as conn:
        row = conn.execute("select pw_hash from users where id=?", (user["id"],)).fetchone()
        if not verify_password(body.current_password, row["pw_hash"]):
            raise bad("현재 비밀번호가 맞지 않습니다.", 401)
        conn.execute(
            "update users set pw_hash=? where id=?", (hash_password(body.new_password), user["id"])
        )
        conn.execute("delete from tokens where user_id=?", (user["id"],))
    return {"ok": True, "message": "비밀번호를 바꿨습니다. 다시 로그인해 주세요."}


# ────────────────────────────────────────────────────────────
# 좌판
# ────────────────────────────────────────────────────────────
def stall_row(r: sqlite3.Row, viewer: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    keys = r.keys()
    reports = r["report_count"] if "report_count" in keys else 0
    return {
        "id": r["id"],
        "category": r["category"],
        "category_label": CATEGORY_LABELS.get(r["category"], "기타"),
        "shout": r["shout"],
        "url": r["url"],
        "platform": r["platform"],
        "shop": r["shop"],
        "shop_kind": r["shop_kind"],
        "biz_status": r["biz_status"],
        "clicks": r["clicks"],
        "hidden": bool(r["hidden"]),
        "report_count": reports,
        "created_at": r["created_at"],
        "updated_at": r["updated_at"],
        "mine": bool(viewer and viewer["id"] == r["user_id"]),
    }


STALL_SELECT = """
select s.*, u.name as shop, u.kind as shop_kind, u.biz_status as biz_status,
       (select count(*) from reports rp where rp.stall_id = s.id and rp.status='open') as report_count
from stalls s join users u on u.id = s.user_id
"""


@app.get("/api/stalls")
def list_stalls(
    request: FastAPIRequest,
    category: Optional[str] = Query(default=None),
    q: Optional[str] = Query(default=None),
    sort: str = Query(default="new"),
    limit: int = Query(default=60, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    user: Optional[Dict[str, Any]] = Depends(current_user_optional),
) -> Dict[str, Any]:
    where = ["s.hidden = 0", "u.kind in ('business','system')"]
    params: List[Any] = []
    if category and category != "all":
        if category not in CATEGORY_IDS:
            raise bad("알 수 없는 카테고리입니다.")
        where.append("s.category = ?")
        params.append(category)
    if q:
        needle = "%" + q.strip()[:60].replace("%", "").replace("_", "") + "%"
        where.append("(s.shout like ? or u.name like ? or s.platform like ?)")
        params.extend([needle, needle, needle])
    order = "s.id desc"
    if sort == "hot":
        order = "s.clicks desc, s.id desc"
    elif sort == "old":
        order = "s.id asc"
    sql_where = " and ".join(where)
    with db() as conn:
        total = conn.execute(
            f"select count(*) c from stalls s join users u on u.id=s.user_id where {sql_where}",
            params,
        ).fetchone()["c"]
        rows = conn.execute(
            f"{STALL_SELECT} where {sql_where} order by {order} limit ? offset ?",
            params + [limit, offset],
        ).fetchall()
    return {
        "ok": True,
        "total": total,
        "items": [stall_row(r, user) for r in rows],
        "limit": limit,
        "offset": offset,
    }


@app.get("/api/stalls/{stall_id}")
def get_stall(stall_id: int, user: Optional[Dict[str, Any]] = Depends(current_user_optional)) -> Dict[str, Any]:
    with db() as conn:
        r = conn.execute(STALL_SELECT + " where s.id = ?", (stall_id,)).fetchone()
    if not r:
        raise bad("좌판을 찾을 수 없습니다.", 404)
    if r["hidden"] and not (user and (user["id"] == r["user_id"] or user["kind"] == "system")):
        raise bad("신고 누적으로 숨김 처리된 좌판입니다.", 404)
    return {"ok": True, "stall": stall_row(r, user)}


@app.get("/api/me/stalls")
def my_stalls(user: Dict[str, Any] = Depends(require_business)) -> Dict[str, Any]:
    with db() as conn:
        rows = conn.execute(
            STALL_SELECT + " where s.user_id = ? order by s.id desc", (user["id"],)
        ).fetchall()
    return {"ok": True, "items": [stall_row(r, user) for r in rows]}


def _clean_shout(shout: str) -> str:
    s = re.sub(r"\s+", " ", (shout or "")).strip()
    if len(s) < 2:
        raise bad("한 줄 홍보 문구를 2자 이상 적어 주세요.")
    if len(s) > 80:
        raise bad("홍보 문구는 80자 이하로 적어 주세요.")
    return s


@app.post("/api/stalls")
def create_stall(
    body: StallIn, user: Dict[str, Any] = Depends(require_business)
) -> Dict[str, Any]:
    shout = _clean_shout(body.shout)
    url, platform = validate_store_url(body.url)
    category = (body.category or "").strip()
    if category not in CATEGORY_IDS:
        category = suggest_category(f"{shout} {url} {user['name']}")
    with db() as conn:
        cnt = conn.execute("select count(*) c from stalls where user_id=?", (user["id"],)).fetchone()["c"]
        if cnt >= MAX_STALLS_PER_USER:
            raise bad(
                f"좌판은 계정당 {MAX_STALLS_PER_USER}개까지 올릴 수 있습니다. "
                "이미 올린 좌판을 수정하거나 삭제한 뒤 새로 올려 주세요."
            )
        dup = conn.execute(
            "select 1 from stalls where user_id=? and url=? and category=?", (user["id"], url, category)
        ).fetchone()
        if dup:
            raise bad("같은 카테고리에 같은 링크의 좌판이 이미 있습니다.", 409)
        ts = iso(now_utc())
        cur = conn.execute(
            "insert into stalls(user_id,category,shout,url,platform,created_at,updated_at)"
            " values(?,?,?,?,?,?,?)",
            (user["id"], category, shout, url, platform, ts, ts),
        )
        sid = cur.lastrowid
        r = conn.execute(STALL_SELECT + " where s.id=?", (sid,)).fetchone()
    return {"ok": True, "stall": stall_row(r, user), "auto_category": not bool(body.category)}


@app.patch("/api/stalls/{stall_id}")
def update_stall(
    stall_id: int, body: StallIn, user: Dict[str, Any] = Depends(require_business)
) -> Dict[str, Any]:
    shout = _clean_shout(body.shout)
    url, platform = validate_store_url(body.url)
    category = (body.category or "").strip()
    if category not in CATEGORY_IDS:
        category = suggest_category(f"{shout} {url} {user['name']}")
    with db() as conn:
        row = conn.execute("select * from stalls where id=?", (stall_id,)).fetchone()
        if not row:
            raise bad("좌판을 찾을 수 없습니다.", 404)
        if row["user_id"] != user["id"]:
            raise bad("내 좌판만 수정할 수 있습니다.", 403)
        conn.execute(
            "update stalls set category=?, shout=?, url=?, platform=?, hidden=0, updated_at=? where id=?",
            (category, shout, url, platform, iso(now_utc()), stall_id),
        )
        # 수정하면 이전 신고는 처리된 것으로 본다.
        conn.execute(
            "update reports set status='resolved', handled_at=? where stall_id=? and status='open'",
            (iso(now_utc()), stall_id),
        )
        r = conn.execute(STALL_SELECT + " where s.id=?", (stall_id,)).fetchone()
    return {"ok": True, "stall": stall_row(r, user)}


@app.delete("/api/stalls/{stall_id}")
def delete_stall(stall_id: int, user: Dict[str, Any] = Depends(require_business)) -> Dict[str, Any]:
    with db() as conn:
        row = conn.execute("select * from stalls where id=?", (stall_id,)).fetchone()
        if not row:
            raise bad("좌판을 찾을 수 없습니다.", 404)
        if row["user_id"] != user["id"]:
            raise bad("내 좌판만 삭제할 수 있습니다.", 403)
        conn.execute("delete from stalls where id=?", (stall_id,))
    return {"ok": True}


@app.post("/api/stalls/{stall_id}/click")
def click_stall(stall_id: int) -> Dict[str, Any]:
    with db() as conn:
        cur = conn.execute("update stalls set clicks = clicks + 1 where id=? and hidden=0", (stall_id,))
        if cur.rowcount == 0:
            raise bad("좌판을 찾을 수 없습니다.", 404)
    return {"ok": True}


# ────────────────────────────────────────────────────────────
# 신고
# ────────────────────────────────────────────────────────────
REPORT_REASONS = {"scam", "spam", "illegal", "other"}


@app.post("/api/stalls/{stall_id}/report")
def report_stall(
    stall_id: int,
    body: ReportIn,
    request: FastAPIRequest,
    user: Optional[Dict[str, Any]] = Depends(current_user_optional),
) -> Dict[str, Any]:
    ip = client_ip(request)
    if not rate_limit(f"report:{ip}", 10, 300):
        raise bad("신고가 너무 많습니다. 잠시 후 다시 시도해 주세요.", 429)
    if body.reason not in REPORT_REASONS:
        raise bad("신고 사유를 선택해 주세요.")
    detail = (body.detail or "").strip()[:300]
    with db() as conn:
        row = conn.execute(
            "select s.*, u.id as owner_id from stalls s join users u on u.id=s.user_id where s.id=?",
            (stall_id,),
        ).fetchone()
        if not row:
            raise bad("좌판을 찾을 수 없습니다.", 404)
        if user and user["id"] == row["user_id"]:
            raise bad("내 좌판은 신고할 수 없습니다.", 400)
        # 같은 사람(IP)이 같은 좌판을 24시간 안에 두 번 신고하지 못하게
        dup = conn.execute(
            "select 1 from reports where stall_id=? and reporter_ip=? and created_at > ?",
            (stall_id, ip, iso(now_utc() - dt.timedelta(hours=24))),
        ).fetchone()
        if dup:
            raise bad("이미 신고한 좌판입니다. 운영자가 확인 중입니다.", 409)
        ts = iso(now_utc())
        conn.execute(
            "insert into reports(stall_id,reason,detail,reporter_id,reporter_ip,status,created_at)"
            " values(?,?,?,?,?,'open',?)",
            (stall_id, body.reason, detail, user["id"] if user else None, ip, ts),
        )
        open_count = conn.execute(
            "select count(*) c from reports where stall_id=? and status='open'", (stall_id,)
        ).fetchone()["c"]
        hidden_now = False
        if open_count >= REPORT_HIDE_THRESHOLD and not row["hidden"]:
            conn.execute("update stalls set hidden=1, updated_at=? where id=?", (ts, stall_id))
            hidden_now = True
    return {
        "ok": True,
        "reports": open_count,
        "hidden": hidden_now or bool(row["hidden"]),
        "message": (
            "신고가 접수되어 이 좌판이 자동으로 숨김 처리되었습니다."
            if hidden_now
            else "신고가 접수되었습니다. 운영자가 확인합니다."
        ),
    }


# ────────────────────────────────────────────────────────────
# 공지
# ────────────────────────────────────────────────────────────
NOTICE_TARGETS = ("seller", "all")
NOTICE_TARGET_LABELS = {"seller": "판매자 전용", "all": "전체 공개"}


def notice_row(r: sqlite3.Row) -> Dict[str, Any]:
    target = r["target"] if r["target"] in NOTICE_TARGETS else "all"
    return {
        "id": r["id"],
        "title": r["title"],
        "body": r["body"],
        "target": target,
        "target_label": NOTICE_TARGET_LABELS[target],
        "active": bool(r["active"]),
        "created_at": r["created_at"],
        "updated_at": r["updated_at"],
    }


def notices_version(items: List[Dict[str, Any]]) -> str:
    """공지 목록이 바뀌면 달라지는 짧은 버전 문자열.
    (프론트의 “오늘 다시 보지 않기” 가 날짜가 바뀌거나 공지가 새로 생기·수정되면 다시 뜨도록)
    수정이 같은 초 안에 일어나도 잡히도록 시각뿐 아니라 내용까지 넣어 해시한다."""
    if not items:
        return "empty"
    raw = json.dumps(
        [
            [n["id"], n["updated_at"], n["title"], n["body"], n["target"], int(n["active"])]
            for n in items
        ],
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def visible_notice_targets(user: Optional[Dict[str, Any]]) -> Tuple[str, ...]:
    """사업자(판매자)만 '판매자 전용' 공지를 볼 수 있다."""
    if user and user.get("kind") == "business":
        return ("all", "seller")
    return ("all",)


@app.get("/api/notices")
def list_notices(
    response: Response,
    user: Optional[Dict[str, Any]] = Depends(current_user_optional),
) -> Dict[str, Any]:
    """활성 공지 — 사업자면 판매자 전용 + 전체, 그 외(비회원·개인)는 전체 공지만."""
    targets = visible_notice_targets(user)
    placeholders = ",".join("?" for _ in targets)
    with db() as conn:
        rows = conn.execute(
            "select * from notices where active = 1"
            f" and target in ({placeholders}) order by id desc limit 20",
            list(targets),
        ).fetchall()
    items = [notice_row(r) for r in rows]
    # 판매자 전용 공지가 공용 캐시로 새어 나가지 않게: 어떤 캐시에도 담지 않는다.
    response.headers["Cache-Control"] = "no-store, private"
    response.headers["Vary"] = "Authorization"
    return {
        "ok": True,
        "items": items,
        "version": notices_version(items),
        "audience": "business" if user and user.get("kind") == "business" else "guest",
    }


def _clean_notice_title(raw: str) -> str:
    t = re.sub(r"\s+", " ", (raw or "")).strip()
    if len(t) < 2:
        raise bad("공지 제목을 2자 이상 적어 주세요.")
    if len(t) > 80:
        raise bad("공지 제목은 80자 이하로 적어 주세요.")
    return t


def _clean_notice_body(raw: str) -> str:
    b = (raw or "").replace("\r\n", "\n").strip()
    if len(b) < 2:
        raise bad("공지 본문을 2자 이상 적어 주세요.")
    if len(b) > 4000:
        raise bad("공지 본문은 4000자 이하로 적어 주세요.")
    return b


def _clean_notice_target(raw: str) -> str:
    t = (raw or "").strip().lower()
    if t not in NOTICE_TARGETS:
        raise bad("공지 대상은 seller(판매자 전용) 또는 all(전체 공개) 중 하나여야 합니다.")
    return t


def _notice_or_404(conn: sqlite3.Connection, notice_id: int) -> sqlite3.Row:
    row = conn.execute("select * from notices where id=?", (notice_id,)).fetchone()
    if not row:
        raise bad("공지를 찾을 수 없습니다.", 404)
    return row


# ────────────────────────────────────────────────────────────
# 관리자
# ────────────────────────────────────────────────────────────
def require_admin(request: FastAPIRequest, x_admin_pin: Optional[str] = Header(default=None)) -> None:
    if not ADMIN_PIN:
        raise bad("관리자 기능이 꺼져 있습니다. 서버 설정(ADMIN_PIN)을 확인해 주세요.", 503)
    ip = client_ip(request)
    # 정상 관리자 화면은 탭 이동·좌판 숨김/삭제로 요청이 잦습니다(창을 넓게).
    # 대신 PIN 이 틀린 시도는 따로 20회/10분 으로 조여 무차별 대입을 막습니다.
    if not rate_limit(f"admin:{ip}", 240, 60):
        raise bad("시도가 너무 많습니다. 잠시 후 다시 시도해 주세요.", 429)
    if not x_admin_pin or not hmac.compare_digest(str(x_admin_pin), ADMIN_PIN):
        if not rate_limit(f"admin-bad:{ip}", 20, 600):
            raise bad("시도가 너무 많습니다. 잠시 후 다시 시도해 주세요.", 429)
        raise bad("관리자 PIN이 맞지 않습니다.", 401)


@app.post("/api/admin/login")
def admin_login(request: FastAPIRequest, x_admin_pin: Optional[str] = Header(default=None)) -> Dict[str, Any]:
    require_admin(request, x_admin_pin)
    return {"ok": True, "message": "관리자 모드로 들어왔습니다."}


@app.get("/api/admin/stats")
def admin_visit_stats(
    request: FastAPIRequest,
    x_admin_pin: Optional[str] = Header(default=None),
) -> Dict[str, Any]:
    """관리자 전용 방문통계 — 오늘/어제, 최근 14일 일별, 누적 합계."""
    require_admin(request, x_admin_pin)
    today = kst_date_str()
    yesterday = kst_date_str(-1)
    dates = [kst_date_str(-i) for i in range(VISIT_STATS_DAYS)]  # 최신순
    oldest = dates[-1]
    with db() as conn:
        rows = conn.execute(
            "select visit_date, count(*) uv, coalesce(sum(hits),0) pv from daily_visits"
            " where visit_date >= ? group by visit_date",
            (oldest,),
        ).fetchall()
        by_day = {r["visit_date"]: {"uv": int(r["uv"] or 0), "pv": int(r["pv"] or 0)} for r in rows}
        uv_sum = conn.execute("select count(*) c from daily_visits").fetchone()["c"]
        pv_sum = conn.execute("select coalesce(sum(hits),0) c from daily_visits").fetchone()["c"]
        businesses = conn.execute("select count(*) c from users where kind='business'").fetchone()["c"]
        personals = conn.execute("select count(*) c from users where kind='personal'").fetchone()["c"]
        stalls = conn.execute("select count(*) c from stalls where hidden=0").fetchone()["c"]
        clicks = conn.execute("select coalesce(sum(clicks),0) c from stalls where hidden=0").fetchone()["c"]
    days = [
        {
            "date": d,
            "uv": by_day.get(d, {}).get("uv", 0),
            "pv": by_day.get(d, {}).get("pv", 0),
        }
        for d in dates
    ]

    def _day(d: str) -> Dict[str, Any]:
        return {"date": d, "uv": by_day.get(d, {}).get("uv", 0), "pv": by_day.get(d, {}).get("pv", 0)}

    return {
        "ok": True,
        "today": _day(today),
        "yesterday": _day(yesterday),
        "days": days,
        "totals": {
            "total_uv_sum": int(uv_sum or 0),
            "total_pv_sum": int(pv_sum or 0),
            "businesses": int(businesses or 0),
            "personals": int(personals or 0),
            "stalls": int(stalls or 0),
            "total_clicks": int(clicks or 0),
        },
    }


@app.get("/api/admin/reports")
def admin_reports(
    request: FastAPIRequest,
    status: str = Query(default="open"),
    limit: int = Query(default=100, ge=1, le=300),
    x_admin_pin: Optional[str] = Header(default=None),
) -> Dict[str, Any]:
    require_admin(request, x_admin_pin)
    where, params = [], []
    if status in ("open", "resolved"):
        where.append("rp.status = ?")
        params.append(status)
    clause = ("where " + " and ".join(where)) if where else ""
    with db() as conn:
        rows = conn.execute(
            f"""
            select rp.*, s.shout, s.url, s.category, s.hidden, u.name as shop, u.kind as shop_kind
            from reports rp
            join stalls s on s.id = rp.stall_id
            left join users u on u.id = s.user_id
            {clause}
            order by rp.id desc limit ?
            """,
            params + [limit],
        ).fetchall()
    items = [
        {
            "id": r["id"],
            "stall_id": r["stall_id"],
            "reason": r["reason"],
            "detail": r["detail"],
            "status": r["status"],
            "created_at": r["created_at"],
            "handled_at": r["handled_at"],
            "stall": {
                "id": r["stall_id"],
                "shout": r["shout"],
                "url": r["url"],
                "category": r["category"],
                "category_label": CATEGORY_LABELS.get(r["category"], "기타"),
                "shop": r["shop"],
                "hidden": bool(r["hidden"]),
            },
        }
        for r in rows
    ]
    return {"ok": True, "items": items}


def admin_stall_row(r: sqlite3.Row) -> Dict[str, Any]:
    """관리자 좌판 관리용 한 줄 — 제목·상점명·링크·상태·신고·클릭을 한 번에 봅니다."""
    reports = int(r["report_count"] or 0)
    return {
        "id": r["id"],
        "user_id": r["user_id"],
        "seller_name": r["shop"],
        "title": r["shout"],
        "shout": r["shout"],
        "shop": r["shop"],
        "shop_kind": r["shop_kind"],
        "biz_status": r["biz_status"],
        "category": r["category"],
        "category_label": CATEGORY_LABELS.get(r["category"], "기타"),
        "url": r["url"],
        "platform": r["platform"],
        "hidden": bool(r["hidden"]),
        "reports": reports,
        "report_count": reports,
        "clicks": int(r["clicks"] or 0),
        "created_at": r["created_at"],
        "updated_at": r["updated_at"],
    }


@app.get("/api/admin/stalls")
def admin_stalls(
    request: FastAPIRequest,
    status: str = Query(default="all"),
    user_id: Optional[int] = Query(default=None, ge=1),
    q: Optional[str] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=300),
    x_admin_pin: Optional[str] = Header(default=None),
) -> Dict[str, Any]:
    """관리자 전용 좌판 관리 — 신고 여부와 상관없이 모든 좌판을 봅니다.
    status(all|visible|hidden) · user_id(특정 사업자) · q(제목·상점명·링크) 로 좁혀 볼 수 있습니다."""
    require_admin(request, x_admin_pin)
    where: List[str] = []
    params: List[Any] = []
    if user_id:
        where.append("s.user_id = ?")
        params.append(user_id)
    if (q or "").strip():
        like = _like_pattern(q)
        where.append(
            "(s.shout like ? escape '\\' or u.name like ? escape '\\'"
            " or s.url like ? escape '\\' or coalesce(s.platform,'') like ? escape '\\')"
        )
        params += [like, like, like, like]
    base = ("where " + " and ".join(where)) if where else ""

    def _with(cond: str) -> str:
        return (base + " and " + cond) if base else ("where " + cond)

    if status == "hidden":
        clause = _with("s.hidden = 1")
    elif status == "visible":
        clause = _with("s.hidden = 0")
    else:
        status = "all"
        clause = base

    with db() as conn:
        rows = conn.execute(
            STALL_SELECT + f" {clause} order by s.id desc limit ?", params + [limit]
        ).fetchall()
        counts = {"all": 0, "visible": 0, "hidden": 0}
        for r in conn.execute(
            f"select s.hidden h, count(*) c from stalls s join users u on u.id = s.user_id"
            f" {base} group by s.hidden",
            params,
        ).fetchall():
            counts["hidden" if r["h"] else "visible"] = int(r["c"] or 0)
        counts["all"] = counts["visible"] + counts["hidden"]
    return {
        "ok": True,
        "status": status,
        "user_id": user_id,
        "q": (q or "").strip(),
        "total": counts[status if status in counts else "all"],
        "counts": counts,
        "items": [admin_stall_row(r) for r in rows],
    }


@app.post("/api/admin/stalls/{stall_id}/hide")
def admin_hide_stall(
    stall_id: int,
    request: FastAPIRequest,
    x_admin_pin: Optional[str] = Header(default=None),
) -> Dict[str, Any]:
    """신고가 없어도 관리자가 직접 좌판을 숨깁니다. 이미 숨어 있으면 그대로 둡니다(멱등)."""
    require_admin(request, x_admin_pin)
    with db() as conn:
        row = conn.execute("select id, hidden from stalls where id=?", (stall_id,)).fetchone()
        if not row:
            raise bad("좌판을 찾을 수 없습니다.", 404)
        changed = not row["hidden"]
        if changed:
            conn.execute(
                "update stalls set hidden=1, updated_at=? where id=?", (iso(now_utc()), stall_id)
            )
    message = f"좌판 #{stall_id} 를 숨겼습니다." if changed else f"좌판 #{stall_id} 는 이미 숨김 상태입니다."
    return {"ok": True, "changed": changed, "hidden": True, "message": message}


@app.delete("/api/admin/stalls/{stall_id}")
def admin_delete_stall(
    stall_id: int,
    request: FastAPIRequest,
    x_admin_pin: Optional[str] = Header(default=None),
) -> Dict[str, Any]:
    require_admin(request, x_admin_pin)
    with db() as conn:
        row = conn.execute("select * from stalls where id=?", (stall_id,)).fetchone()
        if not row:
            raise bad("좌판을 찾을 수 없습니다.", 404)
        conn.execute("delete from stalls where id=?", (stall_id,))
    return {"ok": True, "message": f"좌판 #{stall_id} 를 삭제했습니다."}


@app.post("/api/admin/stalls/{stall_id}/restore")
def admin_restore_stall(
    stall_id: int,
    request: FastAPIRequest,
    x_admin_pin: Optional[str] = Header(default=None),
) -> Dict[str, Any]:
    require_admin(request, x_admin_pin)
    with db() as conn:
        row = conn.execute("select * from stalls where id=?", (stall_id,)).fetchone()
        if not row:
            raise bad("좌판을 찾을 수 없습니다.", 404)
        conn.execute("update stalls set hidden=0, updated_at=? where id=?", (iso(now_utc()), stall_id))
        conn.execute(
            "update reports set status='resolved', handled_at=? where stall_id=? and status='open'",
            (iso(now_utc()), stall_id),
        )
    return {"ok": True, "message": f"좌판 #{stall_id} 를 다시 노출했습니다."}


@app.post("/api/admin/reports/{report_id}/resolve")
def admin_resolve_report(
    report_id: int,
    request: FastAPIRequest,
    x_admin_pin: Optional[str] = Header(default=None),
) -> Dict[str, Any]:
    require_admin(request, x_admin_pin)
    with db() as conn:
        cur = conn.execute(
            "update reports set status='resolved', handled_at=? where id=? and status='open'",
            (iso(now_utc()), report_id),
        )
        if cur.rowcount == 0:
            raise bad("신고를 찾을 수 없습니다.", 404)
    return {"ok": True}


# ────────────────────────────────────────────────────────────
# 관리자 · 공지 관리
# ────────────────────────────────────────────────────────────
@app.get("/api/admin/notices")
def admin_notices(
    request: FastAPIRequest,
    x_admin_pin: Optional[str] = Header(default=None),
) -> Dict[str, Any]:
    require_admin(request, x_admin_pin)
    with db() as conn:
        rows = conn.execute("select * from notices order by id desc").fetchall()
    items = [notice_row(r) for r in rows]
    return {
        "ok": True,
        "items": items,
        "total": len(items),
        "active": sum(1 for n in items if n["active"]),
        "targets": [
            {"id": t, "label": NOTICE_TARGET_LABELS[t]} for t in NOTICE_TARGETS
        ],
    }


@app.post("/api/admin/notices")
def admin_create_notice(
    body: NoticeIn,
    request: FastAPIRequest,
    x_admin_pin: Optional[str] = Header(default=None),
) -> Dict[str, Any]:
    require_admin(request, x_admin_pin)
    title = _clean_notice_title(body.title)
    text = _clean_notice_body(body.body)
    target = _clean_notice_target(body.target)
    ts = iso(now_utc())
    with db() as conn:
        cur = conn.execute(
            "insert into notices(title,body,target,active,created_at,updated_at)"
            " values(?,?,?,?,?,?)",
            (title, text, target, 1 if body.active else 0, ts, ts),
        )
        row = conn.execute("select * from notices where id=?", (cur.lastrowid,)).fetchone()
    return {"ok": True, "notice": notice_row(row), "message": "공지를 등록했습니다."}


@app.patch("/api/admin/notices/{notice_id}")
def admin_update_notice(
    notice_id: int,
    body: NoticePatchIn,
    request: FastAPIRequest,
    x_admin_pin: Optional[str] = Header(default=None),
) -> Dict[str, Any]:
    require_admin(request, x_admin_pin)
    fields: List[str] = []
    values: List[Any] = []
    if body.title is not None:
        fields.append("title = ?")
        values.append(_clean_notice_title(body.title))
    if body.body is not None:
        fields.append("body = ?")
        values.append(_clean_notice_body(body.body))
    if body.target is not None:
        fields.append("target = ?")
        values.append(_clean_notice_target(body.target))
    if body.active is not None:
        fields.append("active = ?")
        values.append(1 if body.active else 0)
    with db() as conn:
        _notice_or_404(conn, notice_id)
        if fields:
            fields.append("updated_at = ?")
            values.append(iso(now_utc()))
            values.append(notice_id)
            conn.execute(f"update notices set {', '.join(fields)} where id=?", values)
        row = conn.execute("select * from notices where id=?", (notice_id,)).fetchone()
    return {"ok": True, "notice": notice_row(row), "message": "공지를 수정했습니다."}


@app.delete("/api/admin/notices/{notice_id}")
def admin_delete_notice(
    notice_id: int,
    request: FastAPIRequest,
    x_admin_pin: Optional[str] = Header(default=None),
) -> Dict[str, Any]:
    require_admin(request, x_admin_pin)
    with db() as conn:
        _notice_or_404(conn, notice_id)
        conn.execute("delete from notices where id=?", (notice_id,))
    return {"ok": True, "message": f"공지 #{notice_id} 를 삭제했습니다."}


# ────────────────────────────────────────────────────────────
# 쪽지 — 관리자 → 개별 사업자
# ────────────────────────────────────────────────────────────
# 보안: 아래 응답은 users 에서 필요한 칸만 골라 내보냅니다.
#       pw_hash·토큰·세션은 어떤 응답에도 넣지 않습니다.
MESSAGE_TITLE_MAX = 80
MESSAGE_BODY_MAX = 2000


def message_row(r: sqlite3.Row) -> Dict[str, Any]:
    return {
        "id": r["id"],
        "user_id": r["user_id"],
        "title": r["title"],
        "body": r["body"],
        "created_at": r["created_at"],
        "read_at": r["read_at"],
        "read": r["read_at"] is not None,
    }


def _clean_message_title(raw: str) -> str:
    t = re.sub(r"\s+", " ", (raw or "")).strip()
    if len(t) < 2:
        raise bad("쪽지 제목을 2자 이상 적어 주세요.")
    if len(t) > MESSAGE_TITLE_MAX:
        raise bad(f"쪽지 제목은 {MESSAGE_TITLE_MAX}자 이하로 적어 주세요.")
    return t


def _clean_message_body(raw: str) -> str:
    b = (raw or "").replace("\r\n", "\n").strip()
    if len(b) < 2:
        raise bad("쪽지 본문을 2자 이상 적어 주세요.")
    if len(b) > MESSAGE_BODY_MAX:
        raise bad(f"쪽지 본문은 {MESSAGE_BODY_MAX}자 이하로 적어 주세요.")
    return b


def _like_pattern(raw: str) -> str:
    """LIKE 검색어 — 사용자가 넣은 %·_ 는 글자 그대로 찾습니다."""
    s = (raw or "").strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{s}%"


@app.get("/api/admin/sellers")
def admin_sellers(
    request: FastAPIRequest,
    q: str = Query(default=""),
    x_admin_pin: Optional[str] = Header(default=None),
) -> Dict[str, Any]:
    """입점 사업자 목록 — 좌판이 많은 순, 같으면 최근 가입 순.
    응답에는 상점명·사업자번호·휴대폰·상태·좌판 수·가입일만 담고
    비밀번호 해시·토큰 같은 보안값은 절대 넣지 않습니다."""
    require_admin(request, x_admin_pin)
    where = "u.kind = 'business'"
    params: List[Any] = []
    if (q or "").strip():
        where += " and (u.name like ? escape '\\' or u.biz_no like ? escape '\\' or u.phone like ? escape '\\')"
        like = _like_pattern(q)
        params += [like, like, like]
    with db() as conn:
        rows = conn.execute(
            f"""
            select u.id, u.name, u.phone, u.biz_no, u.biz_status, u.biz_detail, u.created_at,
                   (select count(*) from stalls s where s.user_id = u.id) as stall_count,
                   (select count(*) from stalls s where s.user_id = u.id and s.hidden = 1) as hidden_count,
                   (select count(*) from seller_messages m where m.user_id = u.id) as message_count,
                   (select count(*) from seller_messages m where m.user_id = u.id and m.read_at is null) as unread_count
            from users u
            where {where}
            order by stall_count desc, u.id desc
            """,
            params,
        ).fetchall()
    items = [
        {
            "id": r["id"],
            "name": r["name"],
            "phone": r["phone"],
            "biz_no": r["biz_no"],
            "biz_status": r["biz_status"],
            "biz_detail": r["biz_detail"],
            "stall_count": int(r["stall_count"] or 0),
            "hidden_count": int(r["hidden_count"] or 0),
            "message_count": int(r["message_count"] or 0),
            "unread_count": int(r["unread_count"] or 0),
            "created_at": r["created_at"],
        }
        for r in rows
    ]
    return {"ok": True, "items": items, "total": len(items)}


@app.post("/api/admin/messages")
def admin_send_message(
    body: AdminMessageIn,
    request: FastAPIRequest,
    x_admin_pin: Optional[str] = Header(default=None),
) -> Dict[str, Any]:
    """특정 사업자에게 쪽지 한 통을 보냅니다."""
    require_admin(request, x_admin_pin)
    title = _clean_message_title(body.title)
    text = _clean_message_body(body.body)
    ts = iso(now_utc())
    with db() as conn:
        target = conn.execute("select id, kind, name from users where id=?", (body.user_id,)).fetchone()
        if not target:
            raise bad("해당 사업자를 찾을 수 없습니다.", 404)
        if target["kind"] != "business":
            raise bad("사업자 회원에게만 쪽지를 보낼 수 있습니다.", 400)
        cur = conn.execute(
            "insert into seller_messages(user_id,title,body,created_at) values(?,?,?,?)",
            (target["id"], title, text, ts),
        )
        row = conn.execute("select * from seller_messages where id=?", (cur.lastrowid,)).fetchone()
    return {
        "ok": True,
        "message": message_row(row),
        "target": {"id": target["id"], "name": target["name"]},
        "notice": f"{target['name']} 님께 쪽지를 보냈습니다.",
    }


@app.get("/api/admin/messages")
def admin_sent_messages(
    request: FastAPIRequest,
    user_id: Optional[int] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=300),
    x_admin_pin: Optional[str] = Header(default=None),
) -> Dict[str, Any]:
    """관리자가 보낸 쪽지 목록 — 사업자별 필터와 읽음 여부(read_at)를 함께 봅니다."""
    require_admin(request, x_admin_pin)
    where = ""
    params: List[Any] = []
    if user_id is not None:
        where = "where m.user_id = ?"
        params.append(user_id)
    with db() as conn:
        rows = conn.execute(
            f"""
            select m.*, u.name as shop, u.kind as shop_kind
            from seller_messages m
            left join users u on u.id = m.user_id
            {where}
            order by m.id desc limit ?
            """,
            params + [limit],
        ).fetchall()
        total = conn.execute("select count(*) c from seller_messages").fetchone()["c"]
        unread = conn.execute(
            "select count(*) c from seller_messages where read_at is null"
        ).fetchone()["c"]
    items = []
    for r in rows:
        item = message_row(r)
        item["shop"] = r["shop"]
        items.append(item)
    return {"ok": True, "items": items, "total": int(total or 0), "unread": int(unread or 0)}


@app.get("/api/messages")
def my_messages(
    response: Response,
    user: Optional[Dict[str, Any]] = Depends(current_user_optional),
) -> Dict[str, Any]:
    """로그인한 사업자 본인에게 온 쪽지 목록 + 미읽음 수.
    비로그인(또는 만료 토큰)이면 빈 목록을 돌려줍니다."""
    response.headers["Cache-Control"] = "no-store, private"
    response.headers["Vary"] = "Authorization"
    if not user:
        return {"ok": True, "items": [], "unread_count": 0}
    with db() as conn:
        rows = conn.execute(
            "select * from seller_messages where user_id=? order by id desc limit 50",
            (user["id"],),
        ).fetchall()
    items = [message_row(r) for r in rows]
    return {
        "ok": True,
        "items": items,
        "unread_count": sum(1 for m in items if not m["read"]),
    }


@app.post("/api/messages/{message_id}/read")
def read_message(
    message_id: int,
    user: Dict[str, Any] = Depends(require_user),
) -> Dict[str, Any]:
    """본인에게 온 쪽지의 read_at 을 기록합니다. 남의 쪽지는 403."""
    with db() as conn:
        row = conn.execute("select * from seller_messages where id=?", (message_id,)).fetchone()
        if not row:
            raise bad("쪽지를 찾을 수 없습니다.", 404)
        if row["user_id"] != user["id"]:
            raise bad("본인에게 온 쪽지만 읽음 처리할 수 있습니다.", 403)
        if row["read_at"] is None:
            conn.execute(
                "update seller_messages set read_at=? where id=?",
                (iso(now_utc()), message_id),
            )
        row = conn.execute("select * from seller_messages where id=?", (message_id,)).fetchone()
    return {"ok": True, "message": message_row(row)}
