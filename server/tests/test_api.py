"""좌판장터 API 자동 테스트.

실행:
    cd server && python -m pytest tests -q
    또는  python tests/run_tests.py
"""
from __future__ import annotations

import pytest

from conftest import auth, make_biz_no, register_business, register_personal


# ────────────────────────── 기본 ──────────────────────────
def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["app"] == "jampan-market"


def test_meta_lists_categories_and_domains(client):
    body = client.get("/api/meta").json()
    ids = [c["id"] for c in body["categories"]]
    assert "camping" in ids and "craft" in ids
    assert "smartstore.naver.com" in body["allowed_domains"]
    assert "bit.ly" in body["blocked_domains"]
    assert body["domain_policy"]["public_domains_allowed"] is True
    assert body["report_hide_threshold"] == 3
    assert {r["id"] for r in body["report_reasons"]} == {"scam", "spam", "illegal", "other"}


def test_seed_only_when_empty(seeded_client):
    items = seeded_client.get("/api/stalls").json()
    assert items["total"] == 6
    first = items["items"][0]
    assert first["shop"] == "RCJ 루체파파"
    assert first["url"].startswith("https://smartstore.naver.com/rubycherrypapa/")
    # 다시 시드해도 늘어나지 않아야 한다
    import server

    server.seed_if_empty()
    assert seeded_client.get("/api/stalls").json()["total"] == 6


# ────────────────────────── 가입 / 로그인 ──────────────────────────
def test_business_register_and_login(client):
    biz = make_biz_no("123456789")
    r = register_business(client, biz_no=biz, shop="루체 공방", pw="goodpass1")
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["token"]
    assert data["user"]["kind"] == "business"
    assert data["user"]["name"] == "루체 공방"
    # API 키가 없는 환경에서는 형식검증 상태로 가입 허용
    assert data["user"]["biz_status"] == "format_ok"
    assert "형식검증" in data["user"]["biz_detail"]

    ok = client.post("/api/auth/login", json={"kind": "business", "biz_no": biz, "password": "goodpass1"})
    assert ok.status_code == 200 and ok.json()["token"]
    bad = client.post("/api/auth/login", json={"kind": "business", "biz_no": biz, "password": "wrongpass"})
    assert bad.status_code == 401


def test_business_register_rejects_bad_checksum(client):
    biz = make_biz_no("123456789")
    wrong = biz[:9] + str((int(biz[9]) + 1) % 10)
    r = register_business(client, biz_no=wrong)
    assert r.status_code == 400
    assert "체크섬" in r.json()["detail"]


def test_business_register_rejects_short_number(client):
    r = register_business(client, biz_no="12345")
    assert r.status_code == 400


def test_duplicate_business_number(client):
    biz = make_biz_no("111222333")
    assert register_business(client, biz_no=biz).status_code == 200
    again = register_business(client, biz_no=biz, shop="다른상점")
    assert again.status_code == 409


def test_personal_register_login_and_duplicate(client):
    r = register_personal(client, phone="010-1234-5678")
    assert r.status_code == 200, r.text
    user = r.json()["user"]
    assert user["kind"] == "personal"
    assert user["phone_masked"] == "010-****-5678"
    assert register_personal(client, phone="01012345678").status_code == 409
    login = client.post("/api/auth/login", json={"kind": "personal", "phone": "01012345678", "password": "secret12"})
    assert login.status_code == 200


def test_personal_rejects_invalid_phone(client):
    assert register_personal(client, phone="02-123-4567").status_code == 400


def test_short_password_rejected(client):
    r = client.post(
        "/api/auth/register",
        json={"kind": "personal", "phone": "01099998888", "password": "123"},
    )
    assert r.status_code == 400


def test_me_and_logout(client):
    token = register_personal(client).json()["token"]
    me = client.get("/api/auth/me", headers=auth(token)).json()
    assert me["user"]["kind"] == "personal"
    assert client.post("/api/auth/logout", headers=auth(token)).status_code == 200
    assert client.get("/api/auth/me", headers=auth(token)).json()["user"] is None


def test_change_password(client):
    token = register_business(client, pw="oldpass1").json()["token"]
    changed = client.post(
        "/api/auth/password",
        headers=auth(token),
        json={"current_password": "oldpass1", "new_password": "newpass1"},
    )
    assert changed.status_code == 200
    # 비밀번호를 바꾸면 기존 토큰은 무효화된다
    assert client.get("/api/auth/me", headers=auth(token)).json()["user"] is None


# ────────────────────────── 좌판 등록·수정·삭제 ──────────────────────────
def test_create_stall_and_auto_category(client):
    token = register_business(client, shop="캠핑상점").json()["token"]
    r = client.post(
        "/api/stalls",
        headers=auth(token),
        json={"shout": "캠핑 화로대 그리들 세트 특가", "url": "https://smartstore.naver.com/abc/products/1"},
    )
    assert r.status_code == 200, r.text
    stall = r.json()["stall"]
    assert stall["category"] == "camping"  # 링크·문구로 자동 분류
    assert stall["platform"] == "스마트스토어"
    assert stall["shop"] == "캠핑상점"
    assert stall["mine"] is True

    # 카테고리를 직접 고르면 그 값이 우선
    r2 = client.post(
        "/api/stalls",
        headers=auth(token),
        json={"category": "craft", "shout": "수제 가죽 지갑", "url": "https://smartstore.naver.com/abc/products/2"},
    )
    assert r2.json()["stall"]["category"] == "craft"

    listing = client.get("/api/stalls", params={"category": "craft"}).json()
    assert listing["total"] == 1
    assert listing["items"][0]["shout"] == "수제 가죽 지갑"


def test_stall_url_without_scheme_is_normalized(client):
    token = register_business(client).json()["token"]
    r = client.post(
        "/api/stalls",
        headers=auth(token),
        json={"shout": "링크 테스트 상품", "url": "smartstore.naver.com/abc/products/3"},
    )
    assert r.status_code == 200
    assert r.json()["stall"]["url"].startswith("https://smartstore.naver.com/")


def test_personal_cannot_create_stall(client):
    token = register_personal(client).json()["token"]
    r = client.post(
        "/api/stalls",
        headers=auth(token),
        json={"shout": "손님 등록 시도", "url": "https://smartstore.naver.com/abc/products/4"},
    )
    assert r.status_code == 403


def test_anonymous_cannot_create_stall(client):
    r = client.post(
        "/api/stalls",
        json={"shout": "비회원 등록 시도", "url": "https://smartstore.naver.com/abc/products/5"},
    )
    assert r.status_code == 401


def test_update_and_delete_own_stall(client):
    token = register_business(client).json()["token"]
    sid = client.post(
        "/api/stalls",
        headers=auth(token),
        json={"shout": "처음 문구", "url": "https://smartstore.naver.com/abc/products/6"},
    ).json()["stall"]["id"]
    upd = client.patch(
        f"/api/stalls/{sid}",
        headers=auth(token),
        json={"category": "food", "shout": "바뀐 문구", "url": "https://brand.naver.com/abc/products/6"},
    )
    assert upd.status_code == 200
    assert upd.json()["stall"]["shout"] == "바뀐 문구"
    assert upd.json()["stall"]["category"] == "food"
    assert client.delete(f"/api/stalls/{sid}", headers=auth(token)).status_code == 200
    assert client.get(f"/api/stalls/{sid}").status_code == 404


def test_cannot_touch_another_shop_stall(client):
    t1 = register_business(client, biz_no=make_biz_no("100000001"), shop="A상점").json()["token"]
    t2 = register_business(client, biz_no=make_biz_no("200000002"), shop="B상점").json()["token"]
    sid = client.post(
        "/api/stalls",
        headers=auth(t1),
        json={"shout": "A 상점 좌판", "url": "https://smartstore.naver.com/a/products/1"},
    ).json()["stall"]["id"]
    assert client.patch(
        f"/api/stalls/{sid}", headers=auth(t2),
        json={"shout": "가로채기", "url": "https://smartstore.naver.com/a/products/1"},
    ).status_code == 403
    assert client.delete(f"/api/stalls/{sid}", headers=auth(t2)).status_code == 403


def test_search_and_sort_and_click(client):
    token = register_business(client, shop="검색상점").json()["token"]
    s1 = client.post("/api/stalls", headers=auth(token),
                     json={"shout": "겨울 방한 귀마개", "url": "https://smartstore.naver.com/s/products/1"}).json()["stall"]["id"]
    client.post("/api/stalls", headers=auth(token),
                json={"shout": "여름 캠핑 의자", "url": "https://smartstore.naver.com/s/products/2"})

    found = client.get("/api/stalls", params={"q": "귀마개"}).json()
    assert found["total"] == 1 and found["items"][0]["id"] == s1

    by_shop = client.get("/api/stalls", params={"q": "검색상점"}).json()
    assert by_shop["total"] == 2

    for _ in range(3):
        assert client.post(f"/api/stalls/{s1}/click").status_code == 200
    hot = client.get("/api/stalls", params={"sort": "hot"}).json()["items"]
    assert hot[0]["id"] == s1 and hot[0]["clicks"] == 3


def test_max_stalls_per_user_defaults_to_three(client):
    """기본 상한은 3개 — 3개까지는 등록되고 4번째는 400 으로 막힌다."""
    assert client.get("/api/meta").json()["max_stalls_per_user"] == 3

    token = register_business(client).json()["token"]
    for i in range(3):
        r = client.post("/api/stalls", headers=auth(token),
                        json={"shout": f"상품 {i}", "url": f"https://smartstore.naver.com/m/products/{i}"})
        assert r.status_code == 200, r.text

    over = client.post("/api/stalls", headers=auth(token),
                       json={"shout": "초과 상품", "url": "https://smartstore.naver.com/m/products/9"})
    assert over.status_code == 400
    assert "3개" in over.json()["detail"]

    mine = client.get("/api/me/stalls", headers=auth(token)).json()["items"]
    assert len(mine) == 3


def test_max_stalls_per_user_env_override(client, monkeypatch):
    """환경변수(MAX_STALLS_PER_USER)로 바꾼 값도 그대로 적용된다."""
    import server

    monkeypatch.setattr(server, "MAX_STALLS_PER_USER", 2)
    token = register_business(client).json()["token"]
    for i in range(2):
        assert client.post("/api/stalls", headers=auth(token),
                           json={"shout": f"상품 {i}", "url": f"https://smartstore.naver.com/m/products/{i}"}).status_code == 200
    over = client.post("/api/stalls", headers=auth(token),
                       json={"shout": "초과 상품", "url": "https://smartstore.naver.com/m/products/9"})
    assert over.status_code == 400


def test_legacy_over_limit_stalls_stay_usable(client, monkeypatch):
    """예전 상한(30개) 시절에 3개를 넘겨 올린 좌판도 조회·수정·삭제는 그대로 된다."""
    import server

    monkeypatch.setattr(server, "MAX_STALLS_PER_USER", 30)
    token = register_business(client).json()["token"]
    ids = []
    for i in range(5):
        r = client.post("/api/stalls", headers=auth(token),
                        json={"shout": f"옛 좌판 {i}", "url": f"https://smartstore.naver.com/old/products/{i}"})
        assert r.status_code == 200, r.text
        ids.append(r.json()["stall"]["id"])

    # 상한을 3개로 내린다 — 기존 좌판은 숨겨지거나 지워지지 않는다.
    monkeypatch.setattr(server, "MAX_STALLS_PER_USER", 3)
    mine = client.get("/api/me/stalls", headers=auth(token)).json()["items"]
    assert len(mine) == 5
    assert {s["id"] for s in mine} == set(ids)

    # 조회(공개 목록)·수정·삭제 모두 정상
    assert client.get(f"/api/stalls/{ids[0]}").status_code == 200
    patched = client.patch(f"/api/stalls/{ids[0]}", headers=auth(token),
                           json={"shout": "고친 문구", "url": "https://smartstore.naver.com/old/products/0"})
    assert patched.status_code == 200, patched.text
    assert patched.json()["stall"]["shout"] == "고친 문구"
    assert client.delete(f"/api/stalls/{ids[1]}", headers=auth(token)).status_code == 200

    # 아직 4개(상한 초과)라 신규 등록은 계속 막힌다.
    assert client.post("/api/stalls", headers=auth(token),
                       json={"shout": "새 좌판", "url": "https://smartstore.naver.com/new/products/1"}).status_code == 400

    # 3개까지 줄이면 다시 등록된다(상한은 '새 등록'에만 적용).
    assert client.delete(f"/api/stalls/{ids[2]}", headers=auth(token)).status_code == 200
    assert client.delete(f"/api/stalls/{ids[3]}", headers=auth(token)).status_code == 200
    ok = client.post("/api/stalls", headers=auth(token),
                     json={"shout": "새 좌판", "url": "https://smartstore.naver.com/new/products/2"})
    assert ok.status_code == 200, ok.text
    assert len(client.get("/api/me/stalls", headers=auth(token)).json()["items"]) == 3


# ────────────────────────── 스토어 링크 도메인 정책 ──────────────────────────
# 화이트리스트 없음: http/https 공개 도메인이면 주요 몰·카페24·아임웹·개인 자사몰 모두 통과.
@pytest.mark.parametrize(
    "url",
    [
        # 기존 주요 쇼핑몰 (이름표 유지)
        "https://smartstore.naver.com/rubycherrypapa/products/13895626283",
        "https://m.smartstore.naver.com/shop/products/1",        # 서브도메인
        "https://brand.naver.com/abc",
        "https://www.coupang.com/vp/products/123",
        "https://link.coupang.com/re/AFF",
        "https://www.11st.co.kr/products/1",
        "https://gmarket.co.kr/item/1",
        "https://www.auction.co.kr/x",
        "https://www.ssg.com/item/1",
        "https://www.idus.com/v2/product/1",
        "https://gift.kakao.com/product/1",
        "https://naver.me/abcdEF",
        # 카페24 · 아임웹 (자사몰 호스팅)
        "https://rubycherrypapa.cafe24.com/product/detail.html?product_no=1",
        "https://cafe24.com/shop",
        "https://rcj-camping.imweb.me/",
        # 개인 자사몰 도메인
        "https://www.mybrandshop.co.kr/products/1",
        "https://shop.ruby-cherry.kr/item/9",
        "https://rubycherrypapa.github.io/jampan-market/",
        # 한글 도메인(IDN)
        "https://내가게.kr/products/1",
        # 스킴 없이 입력해도 https 로 정규화
        "myshop.cafe24.com/product/1",
    ],
)
def test_public_store_domains_allowed(client, url):
    token = register_business(client).json()["token"]
    r = client.post("/api/stalls", headers=auth(token), json={"shout": "등록 도메인 확인", "url": url})
    assert r.status_code == 200, f"{url} -> {r.status_code} {r.text}"


@pytest.mark.parametrize(
    "url, platform",
    [
        ("https://smartstore.naver.com/x/products/1", "스마트스토어"),
        ("https://www.coupang.com/vp/products/1", "쿠팡"),
        ("https://www.11st.co.kr/products/1", "11번가"),
        ("https://www.gmarket.co.kr/item/1", "G마켓"),
        ("https://www.ssg.com/item/1", "SSG"),
        ("https://mystore.cafe24.com/product/1", "카페24"),
        ("https://mystore.imweb.me/", "아임웹"),
        ("https://www.mybrand.co.kr/", "자사몰"),
        ("https://shop.ruby-cherry.kr/", "자사몰"),
    ],
)
def test_platform_names(client, url, platform):
    token = register_business(client).json()["token"]
    r = client.post("/api/stalls", headers=auth(token), json={"shout": "플랫폼 이름표", "url": url})
    assert r.status_code == 200, r.text
    assert r.json()["stall"]["platform"] == platform


@pytest.mark.parametrize(
    "url",
    [
        # 내부망·로컬 주소
        "http://localhost/x",
        "http://localhost:8080/x",
        "https://myshop.local/",
        "https://api.internal/",
        "https://printer.localdomain/",
        "https://app.home.arpa/",
        # IP 주소 (사설·링크로컬·루프백·공인 모두)
        "http://127.0.0.1/",
        "http://127.0.0.1:8001/api/health",
        "http://10.0.0.5/",
        "http://172.16.5.4/shop",
        "http://172.31.0.1/",
        "http://192.168.0.10/admin",
        "http://169.254.169.254/latest/meta-data/",
        "http://0.0.0.0/",
        "http://[::1]/",
        "https://[::1]:8443/x",
        # 단축 URL
        "https://bit.ly/abc123",
        "https://han.gl/abcd",
        "https://tinyurl.com/abcd",
        # 스킴·형식 오류
        "javascript:alert(1)",
        "data:text/html;base64,PHNjcmlwdD4=",
        "ftp://smartstore.naver.com/x",
        "https://shop.example.com:8443/x",   # 포트
        "https://nodot",
        "https://",
        "https://user:pw@myshop.co.kr/x",     # 아이디·비번이 붙은 주소
        "https://my_shop.co.kr/x",            # 쓸 수 없는 문자(_)
        "https://.co.kr/",
        "https://shop..co.kr/",
    ],
)
def test_internal_and_malformed_urls_blocked(client, url):
    token = register_business(client).json()["token"]
    r = client.post("/api/stalls", headers=auth(token), json={"shout": "차단 주소 확인", "url": url})
    assert r.status_code == 400, f"{url} -> {r.status_code} {r.text}"


def test_update_also_enforces_url_policy(client):
    token = register_business(client).json()["token"]
    sid = client.post("/api/stalls", headers=auth(token),
                      json={"shout": "정상 링크", "url": "https://smartstore.naver.com/u/products/1"}).json()["stall"]["id"]
    # 사설 IP 로 바꿔치기 → 차단
    r = client.patch(f"/api/stalls/{sid}", headers=auth(token),
                     json={"shout": "바꿔치기", "url": "http://192.168.0.1/login"})
    assert r.status_code == 400
    # 자사몰 도메인으로 바꾸는 건 허용
    ok = client.patch(f"/api/stalls/{sid}", headers=auth(token),
                      json={"shout": "자사몰로 이동", "url": "https://rubycherrypapa.cafe24.com/product/1"})
    assert ok.status_code == 200
    assert ok.json()["stall"]["platform"] == "카페24"


# ────────────────────────── 신고 / 자동 숨김 ──────────────────────────
def _report(client, sid, reason="scam", ip="1.1.1.1", token=None, detail=None):
    headers = {"x-forwarded-for": ip}
    if token:
        headers.update(auth(token))
    return client.post(f"/api/stalls/{sid}/report", headers=headers,
                       json={"reason": reason, "detail": detail})


def test_report_requires_valid_reason(client):
    token = register_business(client).json()["token"]
    sid = client.post("/api/stalls", headers=auth(token),
                      json={"shout": "신고 대상", "url": "https://smartstore.naver.com/r/products/1"}).json()["stall"]["id"]
    bad = client.post(f"/api/stalls/{sid}/report", json={"reason": "hack"}, headers={"x-forwarded-for": "9.9.9.9"})
    assert bad.status_code == 422 or bad.status_code == 400
    assert client.post("/api/stalls/99999/report", json={"reason": "spam"},
                       headers={"x-forwarded-for": "9.9.9.8"}).status_code == 404


def test_three_reports_auto_hide(client):
    token = register_business(client).json()["token"]
    sid = client.post("/api/stalls", headers=auth(token),
                      json={"shout": "신고 3회 대상", "url": "https://smartstore.naver.com/r/products/2"}).json()["stall"]["id"]

    first = _report(client, sid, ip="2.2.2.2")
    assert first.status_code == 200
    assert first.json()["reports"] == 1 and first.json()["hidden"] is False
    # 같은 IP 가 또 신고하면 막힌다
    assert _report(client, sid, ip="2.2.2.2").status_code == 409
    # 1건일 때는 경고 표시용 카운트만 남고 목록에는 보인다
    assert client.get("/api/stalls").json()["items"][0]["report_count"] == 1

    _report(client, sid, ip="3.3.3.3")
    third = _report(client, sid, ip="4.4.4.4")
    assert third.status_code == 200
    assert third.json()["hidden"] is True
    assert "숨김" in third.json()["message"]

    # 공개 목록/상세에서 사라진다
    assert client.get("/api/stalls").json()["total"] == 0
    assert client.get(f"/api/stalls/{sid}").status_code == 404
    # 사장님은 자기 좌판 목록에서 숨김 상태로 볼 수 있다
    mine = client.get("/api/me/stalls", headers=auth(token)).json()["items"]
    assert mine[0]["hidden"] is True and mine[0]["report_count"] == 3


def test_owner_cannot_report_own_stall(client):
    token = register_business(client).json()["token"]
    sid = client.post("/api/stalls", headers=auth(token),
                      json={"shout": "내 좌판", "url": "https://smartstore.naver.com/r/products/3"}).json()["stall"]["id"]
    assert _report(client, sid, ip="5.5.5.5", token=token).status_code == 400


def test_owner_edit_clears_reports_and_unhides(client):
    token = register_business(client).json()["token"]
    sid = client.post("/api/stalls", headers=auth(token),
                      json={"shout": "신고 후 수정", "url": "https://smartstore.naver.com/r/products/4"}).json()["stall"]["id"]
    for ip in ("6.6.6.1", "6.6.6.2", "6.6.6.3"):
        _report(client, sid, ip=ip)
    assert client.get("/api/stalls").json()["total"] == 0
    fixed = client.patch(f"/api/stalls/{sid}", headers=auth(token),
                         json={"shout": "문제 수정 완료", "url": "https://smartstore.naver.com/r/products/4"})
    assert fixed.status_code == 200
    assert client.get("/api/stalls").json()["total"] == 1


def test_report_rate_limit(client):
    token = register_business(client).json()["token"]
    sid = client.post("/api/stalls", headers=auth(token),
                      json={"shout": "도배 신고", "url": "https://smartstore.naver.com/r/products/5"}).json()["stall"]["id"]
    codes = [_report(client, sid, ip="7.7.7.7").status_code for _ in range(3)]
    assert codes[0] == 200
    assert all(c in (409, 429) for c in codes[1:])


# ────────────────────────── 관리자 ──────────────────────────
ADMIN = {"X-Admin-Pin": "9999"}


def test_admin_requires_pin(client):
    assert client.get("/api/admin/reports").status_code == 401
    assert client.get("/api/admin/reports", headers={"X-Admin-Pin": "0000"}).status_code == 401
    assert client.get("/api/admin/reports", headers=ADMIN).status_code == 200


def test_admin_sees_reports_and_can_delete_any_stall(client):
    owner = register_business(client, shop="신고당한상점").json()["token"]
    sid = client.post("/api/stalls", headers=auth(owner),
                      json={"shout": "사기 의심 좌판", "url": "https://smartstore.naver.com/a/products/9"}).json()["stall"]["id"]
    _report(client, sid, reason="scam", ip="8.8.8.1", detail="입금 후 연락 두절")
    _report(client, sid, reason="spam", ip="8.8.8.2")

    reports = client.get("/api/admin/reports", headers=ADMIN).json()["items"]
    assert len(reports) == 2
    assert {r["reason"] for r in reports} == {"scam", "spam"}
    assert reports[1]["stall"]["id"] == sid
    assert reports[1]["stall"]["shop"] == "신고당한상점"

    assert client.delete(f"/api/admin/stalls/{sid}", headers={"X-Admin-Pin": "1111"}).status_code == 401
    deleted = client.delete(f"/api/admin/stalls/{sid}", headers=ADMIN)
    assert deleted.status_code == 200
    assert client.get(f"/api/stalls/{sid}").status_code == 404
    assert client.get("/api/admin/reports?status=open", headers=ADMIN).json()["items"] == []


def test_admin_can_restore_hidden_stall(client):
    owner = register_business(client).json()["token"]
    sid = client.post("/api/stalls", headers=auth(owner),
                      json={"shout": "복구 대상", "url": "https://smartstore.naver.com/a/products/10"}).json()["stall"]["id"]
    for ip in ("8.8.8.3", "8.8.8.4", "8.8.8.5"):
        _report(client, sid, ip=ip)
    assert client.get("/api/stalls").json()["total"] == 0
    restored = client.post(f"/api/admin/stalls/{sid}/restore", headers=ADMIN)
    assert restored.status_code == 200
    assert client.get("/api/stalls").json()["total"] == 1
    hidden = client.get("/api/admin/stalls?status=hidden", headers=ADMIN).json()
    assert hidden["items"] == []


def test_admin_lists_hidden_stalls(client):
    owner = register_business(client).json()["token"]
    sid = client.post("/api/stalls", headers=auth(owner),
                      json={"shout": "숨김 목록 대상", "url": "https://smartstore.naver.com/a/products/11"}).json()["stall"]["id"]
    for ip in ("8.8.8.6", "8.8.8.7", "8.8.8.8"):
        _report(client, sid, ip=ip)
    hidden = client.get("/api/admin/stalls?status=hidden", headers=ADMIN).json()
    assert [s["id"] for s in hidden["items"]] == [sid]


def test_admin_can_hide_plain_stall_without_reports(client):
    """신고가 한 건도 없는 일반 좌판도 관리자가 바로 숨기고, 다시 노출할 수 있다."""
    seller = register_business(client, shop="도배상점").json()
    sid = client.post("/api/stalls", headers=auth(seller["token"]),
                      json={"shout": "도배 의심 일반 좌판", "url": "https://smartstore.naver.com/a/products/21"}).json()["stall"]["id"]
    assert client.get("/api/stalls").json()["total"] == 1

    # PIN 없이/틀린 PIN 은 401
    assert client.post(f"/api/admin/stalls/{sid}/hide").status_code == 401
    assert client.post(f"/api/admin/stalls/{sid}/hide", headers={"X-Admin-Pin": "0000"}).status_code == 401
    # 숨김 전에는 그대로 노출
    assert client.get("/api/stalls").json()["total"] == 1

    hidden = client.post(f"/api/admin/stalls/{sid}/hide", headers=ADMIN)
    assert hidden.status_code == 200, hidden.text
    assert hidden.json()["hidden"] is True and hidden.json()["changed"] is True
    # 일반 목록에서 사라지고, 관리자 목록에는 숨김으로 남는다
    assert client.get("/api/stalls").json()["total"] == 0
    hidden_list = client.get("/api/admin/stalls?status=hidden", headers=ADMIN).json()
    assert [s["id"] for s in hidden_list["items"]] == [sid]
    assert hidden_list["items"][0]["hidden"] is True

    # 이미 숨김이어도 멱등 — 다시 눌러도 200
    again = client.post(f"/api/admin/stalls/{sid}/hide", headers=ADMIN)
    assert again.status_code == 200 and again.json()["changed"] is False

    # 숨김 해제하면 다시 노출
    assert client.post(f"/api/admin/stalls/{sid}/restore", headers=ADMIN).status_code == 200
    assert client.get("/api/stalls").json()["total"] == 1
    visible = client.get("/api/admin/stalls?status=visible", headers=ADMIN).json()
    assert [s["id"] for s in visible["items"]] == [sid]
    assert visible["items"][0]["hidden"] is False

    # 신고가 쌓이지 않으므로 신고 탭에는 아무것도 없다
    assert client.get("/api/admin/reports?status=open", headers=ADMIN).json()["items"] == []

    # 없는 좌판은 404
    assert client.post("/api/admin/stalls/99999/hide", headers=ADMIN).status_code == 404


def test_admin_can_delete_hidden_plain_stall(client):
    seller = register_business(client).json()["token"]
    sid = client.post("/api/stalls", headers=auth(seller),
                      json={"shout": "삭제할 좌판", "url": "https://smartstore.naver.com/a/products/22"}).json()["stall"]["id"]
    assert client.post(f"/api/admin/stalls/{sid}/hide", headers=ADMIN).status_code == 200
    assert client.delete(f"/api/admin/stalls/{sid}", headers=ADMIN).status_code == 200
    assert client.get(f"/api/stalls/{sid}").status_code == 404
    assert client.get("/api/admin/stalls", headers=ADMIN).json()["total"] == 0


def test_admin_stalls_filter_by_user_and_query(client):
    a = register_business(client, biz_no=make_biz_no("777777777"), shop="첫번째상회").json()
    b = register_business(client, biz_no=make_biz_no("888888888"), shop="두번째상회").json()
    a1 = _mk_stall(client, a["token"], shout="캥거루 워머", url="https://smartstore.naver.com/t/products/31")
    a2 = _mk_stall(client, a["token"], shout="방한 링", url="https://smartstore.naver.com/t/products/32")
    b1 = _mk_stall(client, b["token"], shout="수제 도마", url="https://smartstore.naver.com/t/products/33")
    client.post(f"/api/admin/stalls/{a1}/hide", headers=ADMIN)

    # 사업자별 필터
    only_a = client.get(f"/api/admin/stalls?user_id={a['user']['id']}", headers=ADMIN).json()
    assert sorted(s["id"] for s in only_a["items"]) == sorted([a1, a2])
    assert only_a["total"] == 2
    assert {s["user_id"] for s in only_a["items"]} == {a["user"]["id"]}
    assert only_a["counts"] == {"all": 2, "visible": 1, "hidden": 1}

    # 사업자 + 상태
    hidden_a = client.get(f"/api/admin/stalls?user_id={a['user']['id']}&status=hidden", headers=ADMIN).json()
    assert [s["id"] for s in hidden_a["items"]] == [a1]

    # 제목·상점명·URL 검색
    assert [s["id"] for s in client.get("/api/admin/stalls?q=도마", headers=ADMIN).json()["items"]] == [b1]
    assert [s["id"] for s in client.get("/api/admin/stalls?q=두번째", headers=ADMIN).json()["items"]] == [b1]
    assert [s["id"] for s in client.get("/api/admin/stalls?q=products/32", headers=ADMIN).json()["items"]] == [a2]
    # 검색 + 사업자 조합
    assert client.get(f"/api/admin/stalls?q=도마&user_id={a['user']['id']}", headers=ADMIN).json()["items"] == []
    # LIKE 와일드카드는 글자 그대로(%) — 전부 잡지 않는다
    assert client.get("/api/admin/stalls?q=%25", headers=ADMIN).json()["items"] == []
    assert client.get("/api/admin/stalls?q=_", headers=ADMIN).json()["items"] == []

    # 각 줄에 화면이 쓰는 필드가 다 있다
    row = client.get("/api/admin/stalls?q=캥거루", headers=ADMIN).json()["items"][0]
    for key in ("id", "user_id", "seller_name", "title", "category", "url",
                "hidden", "reports", "clicks", "created_at"):
        assert key in row
    assert row["seller_name"] == "첫번째상회" and row["title"] == "캥거루 워머"
    assert row["hidden"] is True and row["reports"] == 0 and row["clicks"] == 0

    # 권한: PIN 없으면 목록도 못 본다
    assert client.get("/api/admin/stalls?user_id=1").status_code == 401
    # 없는 사업자 필터는 빈 목록
    assert client.get("/api/admin/stalls?user_id=99999", headers=ADMIN).json()["items"] == []


def test_admin_disabled_when_pin_not_configured(client, monkeypatch):
    import server

    monkeypatch.setattr(server, "ADMIN_PIN", "")
    assert client.get("/api/admin/reports", headers=ADMIN).status_code == 503
    assert client.get("/api/admin/notices", headers=ADMIN).status_code == 503


# ────────────────────────── 공지 ──────────────────────────
def _mk_notice(client, title="공지 제목", body="공지 본문입니다.", target="seller", active=True, pin="9999"):
    return client.post(
        "/api/admin/notices",
        headers={"X-Admin-Pin": pin},
        json={"title": title, "body": body, "target": target, "active": active},
    )


def test_notices_empty_by_default_and_not_cached(client):
    """기본 공지를 자동 시드하지 않는다(본문 컨펌 전)."""
    r = client.get("/api/notices")
    assert r.status_code == 200
    body = r.json()
    assert body["items"] == []
    assert body["version"] == "empty"
    assert body["audience"] == "guest"
    # 권한별 내용이므로 공용 캐시에 담기면 안 된다
    assert r.headers["cache-control"].startswith("no-store")
    assert "Authorization" in r.headers.get("vary", "")


def test_seller_notice_only_for_business(client):
    assert _mk_notice(client, title="사장님 공지", body="판매자만 보는 안내", target="seller").status_code == 200
    assert _mk_notice(client, title="전체 공지", body="모두 보는 안내", target="all").status_code == 200

    # 비로그인 손님: seller 공지는 절대 내려오지 않는다
    guest = client.get("/api/notices").json()
    assert [n["title"] for n in guest["items"]] == ["전체 공지"]
    assert guest["audience"] == "guest"
    assert "판매자만" not in client.get("/api/notices").text

    # 개인 회원도 all 만
    ptoken = register_personal(client).json()["token"]
    personal = client.get("/api/notices", headers=auth(ptoken)).json()
    assert [n["title"] for n in personal["items"]] == ["전체 공지"]
    assert personal["audience"] == "guest"

    # 사업자(판매자)는 둘 다, 최신순
    btoken = register_business(client).json()["token"]
    biz = client.get("/api/notices", headers=auth(btoken)).json()
    assert [n["title"] for n in biz["items"]] == ["전체 공지", "사장님 공지"]
    assert biz["audience"] == "business"
    assert {n["target"] for n in biz["items"]} == {"all", "seller"}
    assert biz["items"][1]["target_label"] == "판매자 전용"


def test_inactive_notice_is_not_published(client):
    created = _mk_notice(client, title="숨긴 공지", body="노출하지 않는 본문", target="all", active=False)
    assert created.status_code == 200
    assert created.json()["notice"]["active"] is False
    assert client.get("/api/notices").json()["items"] == []
    # 관리자 목록에는 활성/비활성 모두 보인다
    admin = client.get("/api/admin/notices", headers=ADMIN).json()
    assert admin["total"] == 1 and admin["active"] == 0


def test_admin_notice_crud_requires_pin(client):
    assert client.get("/api/admin/notices").status_code == 401
    assert _mk_notice(client, pin="0000").status_code == 401
    assert client.patch("/api/admin/notices/1", headers={"X-Admin-Pin": "0000"}, json={"active": False}).status_code == 401
    assert client.delete("/api/admin/notices/1", headers={"X-Admin-Pin": "0000"}).status_code == 401
    # 비회원이 일반 토큰으로 관리자 API 를 부를 수 없다
    assert client.get("/api/admin/notices", headers={"Authorization": "Bearer nope"}).status_code == 401


def test_admin_notice_create_update_delete(client):
    created = _mk_notice(client, title="첫 공지", body="여러 줄\n본문입니다.", target="all")
    assert created.status_code == 200, created.text
    nid = created.json()["notice"]["id"]
    assert created.json()["notice"]["active"] is True

    listed = client.get("/api/admin/notices", headers=ADMIN).json()
    assert listed["total"] == 1 and listed["items"][0]["id"] == nid

    # 수정: 대상 바꾸기
    upd = client.patch(f"/api/admin/notices/{nid}", headers=ADMIN,
                       json={"title": "고친 공지", "target": "seller"})
    assert upd.status_code == 200
    assert upd.json()["notice"]["title"] == "고친 공지"
    assert upd.json()["notice"]["target"] == "seller"
    # 판매자 전용으로 바꿨으니 손님에게는 사라진다
    assert client.get("/api/notices").json()["items"] == []

    # 숨김/노출 토글
    assert client.patch(f"/api/admin/notices/{nid}", headers=ADMIN, json={"active": False}).json()["notice"]["active"] is False
    assert client.patch(f"/api/admin/notices/{nid}", headers=ADMIN, json={"active": True}).json()["notice"]["active"] is True

    # 삭제
    assert client.delete(f"/api/admin/notices/{nid}", headers=ADMIN).status_code == 200
    assert client.get("/api/admin/notices", headers=ADMIN).json()["total"] == 0
    assert client.patch(f"/api/admin/notices/{nid}", headers=ADMIN, json={"active": True}).status_code == 404
    assert client.delete(f"/api/admin/notices/{nid}", headers=ADMIN).status_code == 404


def test_notice_validation(client):
    assert _mk_notice(client, title="", body="본문").status_code == 400
    assert _mk_notice(client, title="제목", body="").status_code == 400
    assert _mk_notice(client, title="제목" * 60, body="본문").status_code == 400
    assert _mk_notice(client, title="제목", body="본문", target="everyone").status_code == 400
    nid = _mk_notice(client, title="정상 공지", body="정상 본문", target="all").json()["notice"]["id"]
    assert client.patch(f"/api/admin/notices/{nid}", headers=ADMIN, json={"title": " "}).status_code == 400
    assert client.patch(f"/api/admin/notices/{nid}", headers=ADMIN, json={"target": "boss"}).status_code == 400
    assert client.patch("/api/admin/notices/99999", headers=ADMIN, json={"active": False}).status_code == 404


def test_notice_version_changes_when_notice_added_or_edited(client):
    assert _mk_notice(client, title="버전 공지", body="처음 본문", target="all").status_code == 200
    v1 = client.get("/api/notices").json()["version"]
    nid = client.get("/api/admin/notices", headers=ADMIN).json()["items"][0]["id"]
    client.patch(f"/api/admin/notices/{nid}", headers=ADMIN, json={"body": "고친 본문"})
    v2 = client.get("/api/notices").json()["version"]
    assert v1 != v2
    _mk_notice(client, title="두 번째 공지", body="새 공지", target="all")
    v3 = client.get("/api/notices").json()["version"]
    assert v3 not in (v1, v2)
    # 숨기면 목록에서 빠지므로 버전도 달라진다
    client.patch(f"/api/admin/notices/{nid}", headers=ADMIN, json={"active": False})
    assert client.get("/api/notices").json()["version"] != v3


# ────────────────────────── CORS ──────────────────────────
def test_cors_allows_github_pages_origin(client):
    r = client.options(
        "/api/stalls",
        headers={
            "Origin": "https://rubycherrypapa.github.io",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,content-type",
        },
    )
    assert r.status_code == 200
    assert r.headers["access-control-allow-origin"] == "https://rubycherrypapa.github.io"

    evil = client.options(
        "/api/stalls",
        headers={"Origin": "https://evil.example.com", "Access-Control-Request-Method": "POST"},
    )
    assert evil.headers.get("access-control-allow-origin") in (None, "https://rubycherrypapa.github.io")
    assert evil.headers.get("access-control-allow-origin") != "https://evil.example.com"


# ────────────────────────── 일방문량 통계 ──────────────────────────
def _visit(client, ip="203.0.113.5"):
    return client.post("/api/visit", headers={"x-forwarded-for": ip})


def test_visit_same_ip_is_one_uv_many_pv(client):
    for _ in range(4):
        r = _visit(client, ip="203.0.113.5")
        assert r.status_code == 200
        assert r.json() == {"ok": True}  # 공개 응답에 수치를 넣지 않는다

    stats = client.get("/api/admin/stats", headers=ADMIN).json()
    assert stats["today"]["uv"] == 1
    assert stats["today"]["pv"] == 4
    assert stats["totals"]["total_uv_sum"] == 1
    assert stats["totals"]["total_pv_sum"] == 4


def test_visit_other_ip_adds_uv(client):
    _visit(client, ip="198.51.100.1")
    _visit(client, ip="198.51.100.2")
    _visit(client, ip="198.51.100.2")

    today = client.get("/api/admin/stats", headers=ADMIN).json()["today"]
    assert today["uv"] == 2
    assert today["pv"] == 3


def test_visit_ignores_plain_browsing(client):
    """프론트가 /api/visit 을 부를 때만 카운트 — 다른 조회(헬스체크·목록)는 세지 않는다."""
    client.get("/health")
    client.get("/api/stats")
    client.get("/api/stalls")
    assert client.get("/api/admin/stats", headers=ADMIN).json()["today"]["uv"] == 0


def test_visit_stores_no_plain_ip(client):
    import server

    _visit(client, ip="203.0.113.99")
    with server.db() as conn:
        rows = conn.execute("select ip_hash, visit_date, hits from daily_visits").fetchall()
    assert len(rows) == 1
    h = rows[0]["ip_hash"]
    assert len(h) == 64 and all(c in "0123456789abcdef" for c in h)
    assert "203.0.113.99" not in h
    assert rows[0]["visit_date"] == server.kst_date_str()
    assert rows[0]["hits"] == 1

    # 같은 IP 라도 날짜가 바뀌면 다른 해시
    assert server.visit_ip_hash("203.0.113.99", "2026-01-01") != server.visit_ip_hash(
        "203.0.113.99", "2026-01-02"
    )


def test_admin_stats_requires_pin(client):
    assert client.get("/api/admin/stats").status_code == 401
    assert client.get("/api/admin/stats", headers={"X-Admin-Pin": "0000"}).status_code == 401


def test_admin_stats_returns_14_days_and_totals(client):
    import datetime as dt

    import server

    owner = register_business(client, shop="통계상점").json()["token"]
    sid = client.post(
        "/api/stalls",
        headers=auth(owner),
        json={"shout": "통계용 좌판", "url": "https://smartstore.naver.com/s/products/1"},
    ).json()["stall"]["id"]
    client.post(f"/api/stalls/{sid}/click")
    register_personal(client, phone="01055556666")

    _visit(client, ip="192.0.2.10")
    _visit(client, ip="192.0.2.10")
    _visit(client, ip="192.0.2.11")

    # 14일 창 밖의 옛 기록 — days 에는 없고 누적 합계에는 들어가야 한다
    old = (dt.datetime.now(server.KST).date() - dt.timedelta(days=20)).isoformat()
    ts = server.iso(server.now_utc())
    with server.db() as conn:
        conn.execute(
            "insert into daily_visits(visit_date,ip_hash,hits,first_seen_at,last_seen_at)"
            " values(?,?,?,?,?)",
            (old, "f" * 64, 7, ts, ts),
        )

    body = client.get("/api/admin/stats", headers=ADMIN).json()
    assert body["ok"] is True
    assert body["today"]["date"] == server.kst_date_str()
    assert body["today"]["uv"] == 2 and body["today"]["pv"] == 3
    assert body["yesterday"]["date"] == server.kst_date_str(-1)
    assert body["yesterday"]["uv"] == 0 and body["yesterday"]["pv"] == 0

    days = body["days"]
    assert len(days) == 14
    dates = [d["date"] for d in days]
    assert dates[0] == server.kst_date_str()          # 최신순
    assert dates[-1] == server.kst_date_str(-13)
    assert dates == sorted(dates, reverse=True)
    assert all(len(d["date"]) == 10 and d["uv"] >= 0 and d["pv"] >= 0 for d in days)
    assert days[0]["uv"] == 2 and days[0]["pv"] == 3
    assert sum(d["uv"] for d in days) == 2             # 빈 날은 0 으로 채워짐
    assert old not in dates

    totals = body["totals"]
    assert totals == {
        "total_uv_sum": 3,      # 2 + 옛 기록 1행
        "total_pv_sum": 10,     # 3 + 옛 기록 7
        "businesses": 1,
        "personals": 1,
        "stalls": 1,
        "total_clicks": 1,
    }


def test_public_stats_does_not_leak_visits(client):
    _visit(client, ip="192.0.2.77")
    pub = client.get("/api/stats").json()
    assert set(pub) == {"stalls", "businesses", "new_today", "clicks"}
    assert client.get("/api/meta").status_code == 200


# ────────────────────────── 입점 사업자 목록 · 개별 쪽지 ──────────────────────────
def _mk_stall(client, token, shout="쪽지 테스트 좌판", url="https://smartstore.naver.com/t/products/1"):
    r = client.post("/api/stalls", headers=auth(token), json={"shout": shout, "url": url})
    assert r.status_code == 200, r.text
    return r.json()["stall"]["id"]


def _send(client, user_id, title="쪽지 제목", body="쪽지 본문입니다.", pin="9999"):
    return client.post(
        "/api/admin/messages",
        headers={"X-Admin-Pin": pin},
        json={"user_id": user_id, "title": title, "body": body},
    )


def test_admin_sellers_requires_pin(client):
    assert client.get("/api/admin/sellers").status_code == 401
    assert client.get("/api/admin/sellers", headers={"X-Admin-Pin": "0000"}).status_code == 401
    assert client.get("/api/admin/sellers", headers={"Authorization": "Bearer nope"}).status_code == 401


def test_admin_sellers_lists_business_only_without_secrets(client):
    b1 = register_business(client, biz_no=make_biz_no("111111111"), shop="첫째상점").json()
    b2 = register_business(client, biz_no=make_biz_no("222222222"), shop="둘째상점").json()
    personal = register_personal(client, phone="01077778888").json()
    # 좌판 수: b1 2개, b2 1개
    _mk_stall(client, b1["token"])
    _mk_stall(client, b1["token"], shout="두 번째 좌판", url="https://smartstore.naver.com/t/products/2")
    _mk_stall(client, b2["token"])

    r = client.get("/api/admin/sellers", headers=ADMIN)
    assert r.status_code == 200, r.text
    body = r.json()
    items = body["items"]
    assert body["total"] == 2
    # 좌판 많은 순
    assert [s["id"] for s in items] == [b1["user"]["id"], b2["user"]["id"]]
    assert items[0]["name"] == "첫째상점"
    assert items[0]["stall_count"] == 2 and items[0]["hidden_count"] == 0
    assert items[1]["stall_count"] == 1
    assert len(items[0]["biz_no"]) == 10 and items[0]["created_at"]

    # 비밀번호·토큰 등 보안값은 응답에 절대 없다 (필드 이름 자체가 없어야 한다)
    assert set(items[0]) == {
        "id", "name", "phone", "biz_no", "biz_status", "biz_detail",
        "stall_count", "hidden_count", "message_count", "unread_count", "created_at",
    }
    low = r.text.lower()
    for forbidden in ("pw_hash", "password", "token", "pbkdf2", "sha256"):
        assert forbidden not in low
    # 개인 회원 정보(휴대폰)가 새어 나오지 않는다
    assert personal["user"]["phone_masked"] not in r.text
    assert "01077778888" not in r.text
    # 사업자 가입에는 휴대폰을 받지 않으므로 null 이 정상
    assert items[0]["phone"] is None


def test_admin_sellers_search_filters_by_name_or_biz_no(client):
    b1 = register_business(client, biz_no=make_biz_no("333333333"), shop="검색될상점").json()
    register_business(client, biz_no=make_biz_no("444444444"), shop="안나올상점")
    found = client.get("/api/admin/sellers?q=검색될", headers=ADMIN).json()
    assert [s["id"] for s in found["items"]] == [b1["user"]["id"]]
    assert found["total"] == 1
    # 사업자번호 일부로도 찾는다
    by_no = client.get(f"/api/admin/sellers?q={b1['user']['biz_no'][:5]}", headers=ADMIN).json()
    assert [s["id"] for s in by_no["items"]] == [b1["user"]["id"]]
    # LIKE 와일드카드는 글자 그대로 취급(%) — 전부 매칭되지 않는다
    assert client.get("/api/admin/sellers?q=%25", headers=ADMIN).json()["items"] == []


def test_admin_send_message_and_seller_reads_it(client):
    seller = register_business(client, shop="쪽지받는상점").json()
    sid = seller["user"]["id"]

    sent = _send(client, sid, title="좌판 링크 확인 부탁", body="두 번째 좌판 링크가 404 입니다.\n확인 부탁드려요.")
    assert sent.status_code == 200, sent.text
    msg = sent.json()["message"]
    assert msg["user_id"] == sid and msg["read_at"] is None and msg["read"] is False
    assert sent.json()["target"]["name"] == "쪽지받는상점"

    # 사업자 본인: 목록 + 미읽음 1
    inbox = client.get("/api/messages", headers=auth(seller["token"]))
    assert inbox.status_code == 200
    assert inbox.headers["cache-control"].startswith("no-store")
    assert "Authorization" in inbox.headers.get("vary", "")
    body = inbox.json()
    assert body["unread_count"] == 1
    assert [m["id"] for m in body["items"]] == [msg["id"]]
    assert body["items"][0]["body"].count("\n") == 1

    # 읽음 처리 → read_at 기록, 미읽음 0
    read = client.post(f"/api/messages/{msg['id']}/read", headers=auth(seller["token"]))
    assert read.status_code == 200, read.text
    first_read_at = read.json()["message"]["read_at"]
    assert first_read_at and read.json()["message"]["read"] is True
    assert client.get("/api/messages", headers=auth(seller["token"])).json()["unread_count"] == 0

    # 다시 눌러도 처음 읽은 시각이 유지된다(멱등)
    again = client.post(f"/api/messages/{msg['id']}/read", headers=auth(seller["token"]))
    assert again.status_code == 200 and again.json()["message"]["read_at"] == first_read_at

    # 새 쪽지가 오면 다시 미읽음 1
    _send(client, sid, title="두 번째 쪽지", body="추가 안내입니다.")
    assert client.get("/api/messages", headers=auth(seller["token"])).json()["unread_count"] == 1

    # 관리자 발송 내역 — 읽음 여부와 상점명
    sent_list = client.get("/api/admin/messages", headers=ADMIN).json()
    assert sent_list["total"] == 2 and sent_list["unread"] == 1
    assert sent_list["items"][0]["title"] == "두 번째 쪽지"
    assert all(m["shop"] == "쪽지받는상점" for m in sent_list["items"])
    assert [m["read"] for m in sent_list["items"]] == [False, True]


def test_admin_message_target_and_text_validation(client):
    personal = register_personal(client).json()
    assert _send(client, 99999).status_code == 404
    assert _send(client, personal["user"]["id"]).status_code == 400

    seller = register_business(client).json()
    sid = seller["user"]["id"]
    assert _send(client, sid, title="").status_code == 400
    assert _send(client, sid, title="제" * 81).status_code == 400
    assert _send(client, sid, body="").status_code == 400
    assert _send(client, sid, body="본" * 2001).status_code == 400
    # PIN 없이/틀린 PIN 으로는 보낼 수 없다
    assert client.post("/api/admin/messages", json={"user_id": sid, "title": "제목", "body": "본문"}).status_code == 401
    assert _send(client, sid, pin="0000").status_code == 401
    # 실패한 요청은 저장되지 않는다
    assert client.get("/api/admin/messages", headers=ADMIN).json()["total"] == 0


def test_messages_are_private_to_the_target_seller(client):
    a = register_business(client, biz_no=make_biz_no("555555555"), shop="A상점").json()
    b = register_business(client, biz_no=make_biz_no("666666666"), shop="B상점").json()
    msg_id = _send(client, a["user"]["id"], title="A에게만", body="A 사장님만 보는 쪽지").json()["message"]["id"]

    # 다른 사업자는 목록에 없다
    inbox_b = client.get("/api/messages", headers=auth(b["token"])).json()
    assert inbox_b["items"] == [] and inbox_b["unread_count"] == 0
    # 남의 쪽지 읽음 처리는 403, 없는 쪽지는 404
    assert client.post(f"/api/messages/{msg_id}/read", headers=auth(b["token"])).status_code == 403
    assert client.post("/api/messages/99999/read", headers=auth(a["token"])).status_code == 404
    # 비로그인은 빈 목록 / 읽음 처리는 401
    guest = client.get("/api/messages")
    assert guest.json() == {"ok": True, "items": [], "unread_count": 0}
    assert guest.headers["cache-control"].startswith("no-store")
    assert client.post(f"/api/messages/{msg_id}/read").status_code == 401
    # 개인 회원도 남의 쪽지를 읽을 수 없다
    personal = register_personal(client).json()
    assert client.post(f"/api/messages/{msg_id}/read", headers=auth(personal["token"])).status_code == 403

    # 관리자 발송 내역은 사업자별로 걸러 볼 수 있다
    _send(client, b["user"]["id"], title="B에게", body="B 사장님 안내")
    only_a = client.get(f"/api/admin/messages?user_id={a['user']['id']}", headers=ADMIN).json()
    assert [m["id"] for m in only_a["items"]] == [msg_id]


def test_app_version_is_1_0_10(client):
    import server

    assert server.APP_VERSION == "1.0.10"
    assert client.get("/health").json()["version"] == "1.0.10"
