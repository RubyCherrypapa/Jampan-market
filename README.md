# 좌판장터 (jampan-market)

리니지·데카론 개인상점(좌판) 분위기의 **링크 마켓**.
사업자가 카테고리를 고르고 스토어 링크를 한 줄 홍보 문구와 함께 올리면,
손님은 좌판을 눌러 **바로 그 스토어로 입장**합니다. 결제·배송은 각 스토어에서 일어납니다.

![좌판장터 미리보기](docs/preview-desktop.png)

- **화면 (GitHub Pages, 무료)**: <https://rubycherrypapa.github.io/Jampan-market/>
- **API (오라클 서버, 무료)**: `https://129-203-181-176.sslip.io/market-api`

## 폰 홈화면 앱으로 설치 (PWA)

화면은 설치형 앱(PWA)으로도 열립니다. 주소창 없이 전체 화면으로 뜨고, 첫 화면은 오프라인에서도 열립니다.

- **안드로이드 크롬**: 사이트를 연 뒤 주소창 오른쪽 `⋮` → **앱 설치** (또는 화면 아래 "홈 화면에 추가" 안내)
- **아이폰 사파리**: 공유(□↑) → **홈 화면에 추가**

구성 파일
- `manifest.json` — `icons/icon-192.png`·`icon-512.png`(any), `icon-maskable-512.png`(maskable), `start_url`·`scope` `./`, `display` `standalone`
- `sw.js` — 첫 화면·CSS·JS·아이콘만 캐시(네트워크 우선, 끊기면 캐시). `/market-api/` 와 다른 도메인 요청은 가로채지 않습니다.
- `assets/icon.svg` — 아이콘 원본. PNG 4종은 `python3 tools/make-icons.py` 로 다시 뽑습니다(`pip install resvg-py` 필요).

## 한 줄 설치 (오라클 서버)

```bash
curl -fsSL https://raw.githubusercontent.com/RubyCherrypapa/jampan-market/main/server/install.sh | sudo bash
```

> `jampan-market` 저장소가 아직 없을 때는 같은 파일이 `rcj-dashboard` 저장소 하위에도 있습니다.
> ```bash
> curl -fsSL https://raw.githubusercontent.com/RubyCherrypapa/rcj-dashboard/main/jampan-market/server/install.sh | sudo bash
> ```
> (install.sh 는 두 주소를 차례로 시도하므로 어느 쪽으로 실행해도 됩니다)
>
> **Pages 주소는 저장소 이름을 그대로 따릅니다.** 현재 저장소 이름이 `Jampan-market` 이라 주소가
> `/Jampan-market/` 입니다. 소문자 `/jampan-market/` 로 쓰려면 Settings → Repository name 을
> `jampan-market` 으로 바꾸면 됩니다(기존 URL 은 자동 리디렉트).

설치 스크립트가 하는 일

1. `/opt/jampan-api` 에 API 설치 · `.venv` 구성
2. `jampan-api.service` 등록 (127.0.0.1:8001, 부팅 시 자동 시작)
3. 기존 Caddyfile 의 **사이트 블록 안에 `/market-api/*` 프록시만 덧붙임**
   - `/opt/rcj-api`, `rcj-api.service`, 루트(`/`) 경로는 건드리지 않습니다.
   - 수정 전 백업 → `caddy validate` → 실패하면 자동 원복 → reload
4. `https://<도메인>/market-api/health` 로 동작 확인

설치 중 관리자 PIN 을 묻습니다(엔터를 치면 임의의 6자리가 생성됩니다). 국세청 API 키는 나중에 넣어도 됩니다.

## 기능

### 회원
| 구분 | 가입 정보 | 할 수 있는 일 |
|---|---|---|
| 사업자 | 상호명 + 사업자등록번호(10자리) + 비밀번호 | 좌판 등록·수정·삭제, 신고 알림 확인 |
| 개인 고객 | 휴대폰 번호 + 비밀번호 | 카테고리별 좌판 조회·검색·입장 |
| 비회원 | 없음 | 조회·검색·상점 입장·신고 |

- 비밀번호는 `pbkdf2_hmac(sha256, 260,000회)` 로 해시해 저장합니다. 평문은 저장하지 않습니다.
- 로그인 토큰은 30일 유효하며 DB 에는 sha256 해시만 남습니다.
- 사업자번호는 **10자리 체크섬**으로 먼저 검증하고, `NTS_API_KEY` 가 있으면
  국세청 사업자 상태조회 API 로 **계속사업자 여부**까지 확인합니다.
  키가 없으면 `사업자번호 형식검증 완료(API 연동 대기)` 상태로 가입을 받습니다.

### 좌판
- 카테고리 12종 (캠핑/아웃도어, 공방/수제, 생활/방한, 스포츠/레저, 식품/간식 …)
- 카테고리를 고르지 않으면 **홍보 문구·링크를 보고 자동 분류**합니다.
- 카드의 `상점 입장 →` 은 `target="_blank" rel="noopener noreferrer"` 로 실제 스토어를 엽니다.
- 클릭 수·등록 시각·플랫폼(스마트스토어/쿠팡/…) 표시.
- 사업자 한 명이 올릴 수 있는 좌판은 **기본 3개**(`MAX_STALLS_PER_USER`). 상한을 넘긴 기존 좌판은
  그대로 두고 조회·수정·삭제할 수 있으며, **새 좌판 등록만** 막힙니다.

### 공지 (판매자 전용 / 전체 공개)
- 관리자 모드(`PIN` 입력) → **📢 공지 관리** 탭에서 제목·본문·대상(`판매자 전용`/`전체 공개`)을 정해 등록합니다.
  목록에서 **숨김↔노출** 토글, **수정**, **삭제**가 됩니다.
- 장터 상단(검색·좌판 목록 위)에 노출 중인 공지가 있으면 `📢 [사장님 공지]` / `📢 [공지]` + 제목 배너가 뜨고,
  누르면 전체 본문 모달이 열립니다. 여러 건이면 `외 N건`으로 표시되고 모달에 모두 보입니다.
- **권한**: `판매자 전용` 공지는 사업자 회원에게만 내려갑니다. 비회원·개인 회원 요청에는 `전체 공개` 공지만 응답하며,
  서버가 응답에 `Cache-Control: no-store` 를 붙여 공용 캐시로 새어 나가지 않게 합니다.
- **오늘 다시 보지 않기**: 배너와 본문 모달의 버튼을 누르면 `localStorage`(`jampan.noticeSnooze`)에
  오늘 날짜(`YYYY-MM-DD`)와 그날 본 공지 버전을 저장해, 그날은 배너를 띄우지 않습니다.
  날짜가 바뀌거나 공지가 새로 등록·수정되어 버전(내용 해시)이 달라지면 다시 표시됩니다.
  배너를 닫아도 상단 `📢 공지` 버튼으로 언제든 다시 볼 수 있습니다.
- 로그인/로그아웃하면 공지를 다시 불러옵니다(보이는 공지 범위가 달라지므로).

### 좌판 관리 (관리자 전용)
- 관리자 모드(`PIN` 입력) → **🏪 좌판 관리** 탭. **신고가 아직 안 쌓인 일반 좌판까지** 전부 보이고,
  신고 여부와 상관없이 바로 숨기거나 삭제할 수 있습니다(도배 좌판 대응용).
  - 상태 필터 **전체 / 노출중 / 숨김** + 숫자, **검색**(제목·상점명·링크·플랫폼, `%`·`_` 는 글자 그대로),
    사업자별 필터 배지(`× 전체 보기` 로 해제).
  - 각 좌판에 제목 · 상점명 · 카테고리 · 링크 · 클릭/신고 수 · 등록일 · 현재 상태(`노출중`/`숨김`)를 보여주고,
    노출중이면 **🙈 숨김** · **🗑️ 삭제**, 숨김이면 **👁️ 숨김 해제** · **🗑️ 삭제**(확인 후).
    숨김은 이미 숨어 있어도 그대로 200(멱등), 없는 좌판은 404 입니다.
  - 숨기면 손님 목록(`/api/stalls`)에서 바로 빠지고, 숨김 해제하면 다시 나옵니다. 처리 후 관리자 목록과
    메인 좌판 목록을 함께 새로 고칩니다.
- **👥 입점 사업자** 탭의 각 사업자 행 **🏪 좌판(N개)** 버튼 → 그 사업자 좌판만 걸러 **🏪 좌판 관리** 탭으로 이동합니다.

### 쪽지 (관리자 → 개별 사업자)
- 관리자 모드(`PIN` 입력) → **👥 입점 사업자** 탭에 가입한 사업자 목록이 뜹니다.
  상점명 · 국세청 확인 상태 · 휴대폰 · 사업자번호 · 등록 좌판 수(숨김 포함) · 가입일 · 보낸 쪽지 수를 보여주고,
  좌판이 많은 순(같으면 최근 가입 순)으로 정렬합니다. 상점명·사업자번호·휴대폰으로 바로 검색할 수 있습니다.
  응답에는 필요한 칸만 담고 **비밀번호 해시·토큰은 어떤 경우에도 내려가지 않습니다**.
- 각 사업자 행의 **✉️ 쪽지** 버튼 → 제목(80자)·본문(2000자)을 적어 그 사업자에게만 보냅니다.
  같은 탭 아래 **보낸 쪽지 · 읽음 상태**에서 누가 언제 읽었는지 확인할 수 있습니다.
- 사업자가 로그인하면 미읽음 쪽지가 있을 때 자동으로 **✉️ 내 쪽지함** 모달이 뜹니다(공지 자동 팝업보다 우선, 다른 모달은 덮지 않음).
  **확인(읽음 처리)** 을 누르면 서버에 `read_at` 이 기록되어 다음 접속부터는 자동으로 뜨지 않고,
  상단 **✉️ 쪽지** 버튼(미읽음 배지)으로 언제든 다시 볼 수 있습니다.
- 사업자는 자기에게 온 쪽지만 조회·읽음 처리할 수 있습니다(남의 쪽지는 403, 없는 쪽지는 404).
- 참고: 사업자 가입은 사업자등록번호로만 받기 때문에 목록의 **휴대폰 칸은 대부분 비어 있습니다**(개인 회원만 휴대폰을 받습니다).
  연락처가 필요하면 가입 폼에 휴대폰(선택)을 추가하는 후속 작업이 필요합니다.

### 방문통계 (관리자 전용)
- 관리자 모드(`PIN` 입력) → **📊 방문통계** 탭. 손님에게는 어떤 경로로도 숫자가 내려가지 않습니다.
  - 상단 요약: 오늘 순방문자(UV) · 오늘 조회수(PV) · 어제 대비(PV) · 누적 좌판 클릭 (+ 누적 UV/PV)
  - 최근 14일 일별 표(날짜·순방문자·조회수·막대 그래프) + `↻ 새로고침`. 방문 없는 날은 0 으로 채웁니다.
  - 좌판·사업자·개인 회원 수 요약.
- 집계 방식: 화면이 열릴 때 프론트가 `POST /api/visit` 을 조용히 1회 호출합니다.
  실패해도 화면 동작에는 영향이 없습니다.
  - 날짜는 **KST(UTC+9) 기준**이며, 같은 IP 가 하루에 여러 번 열면 UV 1 · PV N 입니다.
  - IP 원문은 저장하지 않고 `sha256(솔트 | 날짜 | IP)` 해시만 `daily_visits(visit_date, ip_hash, hits)` 에 남깁니다.
    날짜가 달라지면 같은 IP 도 다른 해시가 됩니다(일 단위로만 식별).
  - 서버가 직접 받는 헬스체크·목록 조회는 세지 않습니다(프론트 호출만 카운트).
  - 솔트는 `.env` 의 `JAMPAN_VISIT_SALT` — 바꾸면 그 이후 UV 는 새로 쌓입니다(과거 기록은 유지).

### 스팸·사기 방지 (처음부터 포함)
1. **스토어 링크 도메인 정책** — 화이트리스트 없음
   `http/https` 로 열리는 **공개 도메인이면 모두 등록**됩니다. 스마트스토어·쿠팡 같은 주요 몰은 물론
   **카페24 · 아임웹** 같은 쇼핑몰 호스팅과 **개인 자사몰 도메인**까지 됩니다(이름표는 `카페24`·`아임웹`·`자사몰`).
   프론트와 서버 양쪽에서 검사하고, 서버가 최종 판단합니다. 아래는 계속 거부합니다.
   - `localhost`, `127.0.0.1`, `::1`, 사설·링크로컬 IP(`10.x`·`172.16-31.x`·`192.168.x`·`169.254.x`), IP 주소 그대로
   - 내부망·예약 이름 (`.local`·`.internal`·`.lan`·`.home.arpa`·`.test`·`.invalid`·`.example`)
   - `http/https` 이외의 스킴(`javascript:`, `data:`, `ftp:` …), 포트가 붙은 주소(`:8080`)
   - 단축 URL(`bit.ly`·`han.gl` 등, `naver.me` 는 네이버 스토어 공식 링크라 허용)
   - 형식이 깨진 주소(점 없음, `_` 같은 쓸 수 없는 문자, 아이디·비번이 붙은 주소)
2. **신고**
   카드의 `🚨 신고` → 사유 선택(사기·먹튀 / 스팸 / 불법 링크 / 기타).
   같은 IP 는 24시간에 한 번만 신고할 수 있고, **미처리 신고 3건이면 자동 숨김**됩니다.
   사장님이 내용을 수정하면 신고가 처리되고 다시 노출됩니다.
3. **관리자 모드**
   사이트 footer 의 `관리자` → PIN 입력.
   신고 목록 확인·처리, **신고와 무관하게 어떤 좌판이든 숨김/숨김 해제/삭제**, 공지 관리, 방문통계, 입점 사업자 쪽지.

## API

모든 경로는 공개 주소 기준 `https://<도메인>/market-api` 뒤에 붙습니다.
(Caddy `handle_path` 가 접두사를 떼고 앱에는 `/api/...` 로 전달)

| 메서드 | 경로 | 설명 |
|---|---|---|
| GET | `/api/health` | 상태 확인 |
| GET | `/api/meta` | 카테고리·주요 쇼핑몰 목록·차단 도메인·신고 사유 |
| GET | `/api/stats` | 좌판 수·상점 수·오늘 등록 |
| POST | `/api/biz/check` | 사업자번호 검증(가입 전 미리 확인) |
| POST | `/api/auth/register` | 가입 (`kind=business\|personal`) |
| POST | `/api/auth/login` | 로그인 |
| GET | `/api/auth/me` | 내 정보 |
| POST | `/api/auth/logout` | 로그아웃 |
| POST | `/api/auth/password` | 비밀번호 변경 |
| GET | `/api/stalls` | 좌판 목록 (`category`, `q`, `sort=new\|hot`, `limit`, `offset`) |
| GET | `/api/stalls/{id}` | 좌판 상세 |
| POST | `/api/stalls` | 좌판 등록 (사업자) |
| PATCH | `/api/stalls/{id}` | 좌판 수정 (본인) |
| DELETE | `/api/stalls/{id}` | 좌판 삭제 (본인) |
| POST | `/api/stalls/{id}/click` | 입장 클릭 집계 |
| POST | `/api/stalls/{id}/report` | 신고 |
| POST | `/api/visit` | 오늘(KST) 방문 1회 기록 — 응답은 `{"ok": true}` 뿐, 수치 없음 |
| GET | `/api/me/stalls` | 내 좌판 |
| GET | `/api/notices` | 활성 공지 (사업자면 판매자 전용 + 전체, 그 외는 전체만) |
| POST | `/api/admin/login` | 관리자 PIN 확인 (`X-Admin-Pin`) |
| GET | `/api/admin/stats` | 방문통계 — 오늘/어제·최근 14일·누적 (`X-Admin-Pin` 필수) |
| GET | `/api/admin/reports` | 신고 목록 |
| GET | `/api/admin/stalls` | 좌판 전체 목록 — `status=all\|visible\|hidden`, `user_id`, `q`(제목·상점명·링크), `limit` (각 줄에 `title`·`seller_name`·`reports`·`counts` 포함) |
| DELETE | `/api/admin/stalls/{id}` | 관리자 강제 삭제 |
| POST | `/api/admin/stalls/{id}/hide` | 관리자 직접 숨김 (신고 무관·멱등, 없으면 404) |
| POST | `/api/admin/stalls/{id}/restore` | 숨김 해제 |
| POST | `/api/admin/reports/{id}/resolve` | 신고 처리 |
| GET | `/api/admin/notices` | 공지 전체 목록 (활성/비활성 포함) |
| POST | `/api/admin/notices` | 공지 등록 (`title`, `body`, `target`, `active`) |
| PATCH | `/api/admin/notices/{id}` | 공지 수정 (부분 수정) |
| DELETE | `/api/admin/notices/{id}` | 공지 삭제 |

API 문서(FastAPI Swagger): `https://<도메인>/market-api/api/docs`

## 로컬에서 돌려보기

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r server/requirements-dev.txt

# API (8001) + 화면을 한 주소에서 같이 보기
JAMPAN_DB=./dev.db ADMIN_PIN=0514 python preview.py
# → http://127.0.0.1:8099

# 테스트
cd server && python -m pytest tests -q     # 116개
```

화면만 따로 띄울 때는 `python3 -m http.server 8080` 후
`http://localhost:8080/?api=http://127.0.0.1:8001` 로 열면 됩니다.
(`?api=` 는 그 브라우저에만 임시로 저장됩니다)

## 운영 메모

- 데이터: `/opt/jampan-api/data/jampan.db` (SQLite WAL). 백업은 이 파일만 복사하면 됩니다.
- 설정: `/opt/jampan-api/.env` → 수정 후 `sudo systemctl restart jampan-api`
- **코드만 갱신**(재설치 없이): 서버에서 아래 한 줄을 실행하면 `server.py` 를 새로 받고 재시작합니다.
  DB 테이블(`notices`·`daily_visits` 등)은 재시작할 때 자동으로 만들어집니다(기존 데이터는 그대로).
  ```bash
  sudo curl -fsSL https://raw.githubusercontent.com/RubyCherrypapa/Jampan-market/main/server/server.py -o /opt/jampan-api/server.py && sudo systemctl restart jampan-api && sleep 1 && curl -fsS https://129-203-181-176.sslip.io/market-api/health
  ```
- **1인당 좌판 3개만 켜기** (코드 교체 없이 `.env` 한 줄). 구버전 서버 코드도 이 값을 읽으므로
  이 한 줄이면 바로 적용됩니다.
  ```bash
  sudo sed -i 's/^MAX_STALLS_PER_USER=.*/MAX_STALLS_PER_USER=3/' /opt/jampan-api/.env && sudo systemctl restart jampan-api && sleep 1 && curl -fsS https://129-203-181-176.sslip.io/market-api/api/meta | grep -o '"max_stalls_per_user":[0-9]*'
  ```
- **코드 + 설정 함께 갱신** (예: 1인당 좌판 3개 제한). `.env` 의 `MAX_STALLS_PER_USER` 까지 3으로 바꾸고 재시작한 뒤,
  `/api/meta` 가 `"max_stalls_per_user":3` 을 내려주는지 확인합니다. 쪽지 기능(`seller_messages` 테이블)은
  재시작할 때 자동으로 만들어집니다.
  ```bash
  sudo curl -fsSL https://raw.githubusercontent.com/RubyCherrypapa/Jampan-market/main/server/server.py -o /opt/jampan-api/server.py && sudo sed -i 's/^MAX_STALLS_PER_USER=.*/MAX_STALLS_PER_USER=3/' /opt/jampan-api/.env && sudo systemctl restart jampan-api && sleep 1 && curl -fsS https://129-203-181-176.sslip.io/market-api/health && curl -fsS https://129-203-181-176.sslip.io/market-api/api/meta | grep -o '"max_stalls_per_user":[0-9]*'
  ```
- 관리자 PIN 변경: `.env` 의 `ADMIN_PIN` 수정 후 재시작. 비워 두면 관리자 기능이 꺼집니다.
- 방문통계 솔트: `.env` 의 `JAMPAN_VISIT_SALT` (바꾸면 이후 UV 가 새로 쌓입니다). 통계는 `daily_visits` 테이블에 쌓입니다.
- 국세청 검증 켜기: 공공데이터포털에서 *국세청_사업자등록 상태조회* 활용신청 → `NTS_API_KEY` 에 인증키.
- 도메인 차단 추가: `.env` 의 `JAMPAN_BLOCKED_DOMAINS` (쉼표 구분).
  기본으로는 단축 URL 서비스만 막고, 그 밖의 공개 도메인은 모두 허용합니다.
  (예전 `ALLOWED_DOMAINS` 화이트리스트는 없어졌습니다 — 설정이 남아 있어도 무시됩니다.)
- 신고 자동 숨김 기준: `REPORT_HIDE_THRESHOLD` (기본 3)
- 1인당 좌판 수: `MAX_STALLS_PER_USER` (기본 **3**). 값을 늘리려면 `.env` 수정 후 재시작.
  이미 상한을 넘겨 등록된 좌판은 지워지지 않고, 조회·수정·삭제·노출은 그대로 됩니다(신규 등록만 차단).
- 초기 예시 좌판: DB 가 비어 있을 때만 삽입됩니다(`JAMPAN_SEED=0` 으로 끌 수 있음).
  지우고 싶으면 관리자 모드에서 삭제하거나 `data/jampan.db` 를 지우고 재시작하세요.
- **주의**: 기존 RCJ 현황판 설치 스크립트(`rcj-dashboard/server/install.sh`)를 다시 돌리면
  Caddyfile 이 새로 생성되어 `/market-api` 설정이 사라집니다. 그때는 이 저장소의 `install.sh` 를
  한 번 더 실행하면 됩니다.

## 구성

```
index.html               화면 (GitHub Pages 루트)
assets/style.css         스타일
assets/app.js            화면 로직 (의존성 없음)
assets/config.js         API 주소 설정
manifest.json, icon.svg  홈화면 추가용
server/server.py         FastAPI + SQLite
server/install.sh        원클릭 설치 (Caddy 안전 편집 포함)
server/caddy_add_market_api.py  Caddyfile 안전 편집기 (백업/검증/원복)
server/tests/            pytest 자동 테스트
preview.py               로컬 미리보기(화면+API 한 주소)
```
