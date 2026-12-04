/* 좌판장터 프론트엔드 (의존성 없음)
   ────────────────────────────────────────────
   · 비회원: 카테고리별 좌판 조회 · 검색 · 상점 입장(새 탭) · 신고
   · 사업자: 좌판 등록·수정·삭제 + 카테고리 자동 분류
   · 개인: 휴대폰 가입 후 좌판 둘러보기
   · 관리자: PIN 으로 신고 목록·전체 좌판 조회/숨김·해제/삭제 · 공지 관리 · 방문통계 · 입점 사업자 목록·개별 쪽지
   · 사업자: 내게 온 쪽지 확인(미읽음 자동 팝업)
*/
(function () {
  'use strict';

  const CFG = window.JAMPAN_CONFIG || {};
  const params = new URLSearchParams(location.search);

  const LS_TOKEN = 'jampan.token';
  const LS_API = 'jampan.apiBase';
  const LS_NOTICE_SNOOZE = 'jampan.noticeSnooze';

  function resolveApiBase() {
    const fromQuery = params.get('api');
    if (fromQuery) {
      try { localStorage.setItem(LS_API, fromQuery); } catch (e) {}
      return fromQuery.replace(/\/+$/, '');
    }
    let stored = '';
    try { stored = localStorage.getItem(LS_API) || ''; } catch (e) {}
    return (stored || CFG.API_BASE || '').replace(/\/+$/, '');
  }

  const API_BASE = resolveApiBase();

  const state = {
    token: null,
    user: null,
    meta: null,
    stalls: [],
    total: 0,
    category: 'all',
    sort: 'new',
    q: '',
    offline: false,
    loading: false,
    adminPin: '',
    adminTab: 'reports',
    reportReason: 'scam',
    notices: [],
    noticeVersion: '',
    noticeEditingId: null,
    noticeAutoShown: false,   // 이번 세션에서 공지 자동 팝업을 이미 띄웠는지
    messages: [],             // 내게 온 쪽지(사업자)
    msgUnread: 0,
    msgAutoShown: false,      // 이번 세션에서 쪽지 자동 팝업을 이미 띄웠는지
    sellerQ: '',              // 관리자 · 입점 사업자 검색어
    stallQ: '',               // 관리자 · 좌판 관리 검색어
    stallStatus: 'all',       // 관리자 · 좌판 관리 상태 필터(all/visible/hidden)
    stallUser: null,          // 관리자 · 좌판 관리 사업자 필터 {id, name}
  };

  // ── 작은 도우미 ──────────────────────────────
  const $ = (sel, root) => (root || document).querySelector(sel);
  const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));

  function esc(v) {
    return String(v == null ? '' : v)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }

  function safeUrl(u) {
    const s = String(u || '').trim();
    return /^https?:\/\//i.test(s) ? s : '';
  }

  function hostOf(u) {
    try { return new URL(/^https?:\/\//i.test(u) ? u : 'https://' + u).hostname.toLowerCase(); }
    catch (e) { return ''; }
  }

  // ── 스토어 링크 정책 (서버와 같은 규칙의 축약판 — 최종 판단은 서버가 합니다) ──
  // 화이트리스트 없음: http/https 공개 도메인이면 주요 몰·카페24·아임웹·개인 자사몰 모두 통과.
  const URL_HINT = '스마트스토어·쿠팡 같은 주요 몰은 물론, 카페24·아임웹·개인 자사몰 주소도 등록할 수 있습니다.';
  const BLOCKED_HOST_SUFFIXES = ['localhost', 'local', 'localdomain', 'internal', 'lan', 'home.arpa', 'test', 'invalid', 'example'];
  const SHORTENER_DOMAINS = [
    'bit.ly', 'bitly.com', 't.co', 'goo.gl', 'is.gd', 'v.gd', 'ow.ly', 'buff.ly',
    'tinyurl.com', 'cutt.ly', 'rebrand.ly', 'shorturl.at', 'han.gl', 'buly.kr', 'me2.do', 'url.kr', 'vo.la',
  ];
  const IPV4_RE = /^\d{1,3}(\.\d{1,3}){3}$/;

  function blockedDomainList() {
    const extra = (state.meta && state.meta.blocked_domains) || [];
    return SHORTENER_DOMAINS.concat(extra.filter((d) => SHORTENER_DOMAINS.indexOf(d) === -1));
  }

  function hitsSuffix(host, list) {
    return list.some((d) => host === d || host.endsWith('.' + d));
  }

  function hostShapeOk(h) {
    if (!h || h.length > 253) return false;
    return h.split('.').every((lbl) => /^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$/.test(lbl));
  }

  // { ok, host, msg } — 서버가 최종 확인합니다.
  function checkStoreUrl(u) {
    const raw = String(u || '').trim();
    if (!raw) return { ok: false, msg: '스토어 링크를 입력해 주세요.' };
    let s = raw;
    if (!/^[a-z][a-z0-9+.-]*:/i.test(s)) s = 'https://' + s.replace(/^\/+/, '');
    let url;
    try { url = new URL(s); } catch (e) { return { ok: false, msg: '주소 형식이 올바르지 않습니다.' }; }
    if (url.protocol !== 'http:' && url.protocol !== 'https:') {
      return { ok: false, msg: 'http:// 또는 https:// 링크만 등록할 수 있습니다.' };
    }
    if (url.username || url.password) return { ok: false, msg: '올바른 스토어 주소가 아닙니다.' };
    if (url.port) return { ok: false, msg: '포트 번호가 붙은 주소는 등록할 수 없습니다.' };
    const h = url.hostname.toLowerCase().replace(/\.$/, '');
    if (!h) return { ok: false, msg: '올바른 스토어 주소가 아닙니다.' };
    if (h.indexOf(':') !== -1 || IPV4_RE.test(h)) {
      return { ok: false, msg: 'IP 주소로 된 링크는 등록할 수 없습니다. 도메인 주소를 넣어 주세요.' };
    }
    if (hitsSuffix(h, BLOCKED_HOST_SUFFIXES)) return { ok: false, msg: 'localhost·내부망 주소는 등록할 수 없습니다.' };
    if (h.indexOf('.') === -1) return { ok: false, msg: '도메인 형식이 아닙니다. (예: 내스토어.cafe24.com)' };
    if (!hostShapeOk(h)) return { ok: false, msg: '도메인 형식이 올바르지 않습니다.' };
    const tld = h.split('.').pop();
    if (!/^xn--/.test(tld) && !/^[a-z]{2,24}$/.test(tld)) return { ok: false, msg: '도메인 형식이 올바르지 않습니다.' };
    if (hitsSuffix(h, blockedDomainList())) return { ok: false, msg: '단축 URL 은 등록할 수 없습니다. 실제 스토어 주소를 넣어 주세요.' };
    return { ok: true, host: h };
  }

  // 이름표(platform) 표시용 — 서버 platform_name() 과 같은 순서
  const PLATFORM_TABLE = [
    ['smartstore.naver.com', '스마트스토어'], ['brand.naver.com', '브랜드스토어'],
    ['shopping.naver.com', '네이버쇼핑'], ['naver.me', '네이버 링크'], ['coupang.com', '쿠팡'],
    ['11st.co.kr', '11번가'], ['gmarket.co.kr', 'G마켓'], ['auction.co.kr', '옥션'], ['ssg.com', 'SSG'],
    ['lotteon.com', '롯데온'], ['lotte.com', '롯데백화점'], ['hmall.com', '현대H몰'], ['interpark.com', '인터파크'],
    ['idus.com', '아이디어스'], ['zigzag.kr', '지그재그'], ['ably.com', '에이블리'], ['brandi.co.kr', '브랜디'],
    ['musinsa.com', '무신사'], ['29cm.co.kr', '29CM'], ['kream.co.kr', 'KREAM'], ['ohou.se', '오늘의집'],
    ['kurly.com', '마켓컬리'], ['oliveyoung.co.kr', '올리브영'], ['daangn.com', '당근'], ['kakao.com', '카카오쇼핑'],
    ['cafe24.com', '카페24'], ['imweb.me', '아임웹'],
  ];

  function platformOfHost(h) {
    for (const [d, name] of PLATFORM_TABLE) {
      if (h === d || h.endsWith('.' + d)) return name;
    }
    return '자사몰';
  }

  function fmtWhen(iso) {
    const d = new Date(iso);
    if (isNaN(d.getTime())) return '';
    const diff = (Date.now() - d.getTime()) / 1000;
    if (diff < 60) return '방금 등록';
    if (diff < 3600) return Math.floor(diff / 60) + '분 전';
    if (diff < 86400) return Math.floor(diff / 3600) + '시간 전';
    if (diff < 86400 * 7) return Math.floor(diff / 86400) + '일 전';
    const kst = new Date(d.getTime() + 9 * 3600 * 1000);
    return (kst.getUTCMonth() + 1) + '월 ' + kst.getUTCDate() + '일';
  }

  function fmtPhone(p) {
    const d = String(p || '').replace(/\D/g, '');
    if (d.length === 11) return d.slice(0, 3) + '-' + d.slice(3, 7) + '-' + d.slice(7);
    if (d.length === 10) return d.slice(0, 3) + '-' + d.slice(3, 6) + '-' + d.slice(6);
    return String(p || '');
  }

  function fmtBizNo(v) {
    const d = String(v || '').replace(/\D/g, '');
    return d.length === 10 ? d.slice(0, 3) + '-' + d.slice(3, 5) + '-' + d.slice(5) : String(v || '');
  }

  function bizStatusBadge(s) {
    if (s.biz_status === 'verified') return '<span class="badge badge-ok">✔ 국세청 확인</span>';
    if (s.biz_status === 'format_ok') return '<span class="badge badge-wait">✔ 번호 확인</span>';
    if (s.biz_status === 'closed') return '<span class="badge badge-wait">휴·폐업</span>';
    return '<span class="badge badge-wait">확인 대기</span>';
  }

  function toast(msg, kind) {
    const wrap = $('#toastWrap');
    const el = document.createElement('div');
    el.className = 'toast ' + (kind || 'info');
    el.textContent = msg;
    wrap.appendChild(el);
    setTimeout(() => { el.style.opacity = '0'; el.style.transition = 'opacity .25s'; }, 2600);
    setTimeout(() => el.remove(), 2950);
  }

  // 카카오/네이버 등에서 흔한 키워드로 카테고리 추천 (서버와 같은 규칙의 축약판)
  const CAT_WORDS = [
    ['camping', ['캠핑', '차박', '화로', '그리들', '버너', '텐트', '랜턴', '코펠', '방풍', '가스', '워머', '낚시']],
    ['craft', ['공방', '수제', '가죽', '앞치마', '원목', '도자기', '핸드메이드', '각인', '자수']],
    ['living', ['방한', '커튼', '문풍지', '귀마개', '토시', '러그', '이불', '담요', '주방', '수납', '욕실']],
    ['sports', ['고글', '자전거', '등산', '헬스', '요가', '운동', '골프', '스포츠']],
    ['food', ['식품', '간식', '닭갈비', '과일', '커피', '김치', '정육', '수산']],
    ['fashion', ['의류', '원피스', '티셔츠', '바지', '패딩', '신발', '가방']],
    ['beauty', ['화장품', '스킨', '로션', '세럼', '쿠션', '향수', '뷰티']],
    ['digital', ['가전', '충전', '케이블', '이어폰', '키보드', '모니터']],
    ['kids', ['아동', '유아', '키즈', '백팩', '장난감', '기저귀']],
    ['pet', ['반려', '강아지', '고양이', '펫', '사료']],
    ['hobby', ['도서', '그림', '미술', '악기', '보드게임', '취미']],
  ];

  function suggestCategory(text) {
    const low = String(text || '').toLowerCase();
    for (const [cat, words] of CAT_WORDS) {
      if (words.some((w) => low.includes(w))) return cat;
    }
    return 'etc';
  }

  function categoryLabel(id) {
    const found = (state.meta && state.meta.categories || []).find((c) => c.id === id);
    return found ? found.label : '기타';
  }

  function categoryEmoji(id) {
    const found = (state.meta && state.meta.categories || []).find((c) => c.id === id);
    return found ? found.emoji : '📦';
  }

  // ── API ──────────────────────────────────────
  async function api(path, opts) {
    const o = opts || {};
    const method = o.method || 'GET';
    if (state.offline && method !== 'GET') {
      const err = new Error('서버 설치 전입니다. 오라클 서버에서 install.sh 를 먼저 실행해 주세요.');
      err.offline = true;
      throw err;
    }
    const headers = {};
    if (o.body !== undefined) headers['Content-Type'] = 'application/json';
    if (state.token) headers['Authorization'] = 'Bearer ' + state.token;
    if (o.adminPin) headers['X-Admin-Pin'] = o.adminPin;

    let res;
    try {
      res = await fetch(API_BASE + path, {
        method: method,
        headers,
        body: o.body !== undefined ? JSON.stringify(o.body) : undefined,
        cache: 'no-store',
      });
    } catch (e) {
      const err = new Error('서버에 연결하지 못했습니다.');
      err.network = true;
      throw err;
    }
    let data = null;
    try { data = await res.json(); } catch (e) { /* empty body */ }
    if (!res.ok) {
      let msg = (data && (data.detail || data.message)) || ('요청에 실패했습니다. (' + res.status + ')');
      if (Array.isArray(msg)) msg = msg.map((m) => m.msg || JSON.stringify(m)).join(' / ');
      const err = new Error(msg);
      err.status = res.status;
      throw err;
    }
    return data;
  }

  // ── 초기 데이터 ──────────────────────────────
  async function loadMeta() {
    try {
      state.meta = await api('/api/meta', {});
      state.offline = false;
    } catch (e) {
      state.offline = true;
      state.offlineReason = e.status ? ('HTTP ' + e.status) : '연결 실패';
      state.meta = {
        categories: [
          { id: 'camping', label: '캠핑/아웃도어', emoji: '⛺', count: 2 },
          { id: 'craft', label: '공방/수제', emoji: '🪵', count: 2 },
          { id: 'living', label: '생활/방한', emoji: '🧣', count: 1 },
          { id: 'sports', label: '스포츠/레저', emoji: '🎣', count: 1 },
          { id: 'food', label: '식품/간식', emoji: '🍱', count: 0 },
          { id: 'fashion', label: '패션/의류', emoji: '👕', count: 0 },
          { id: 'beauty', label: '뷰티/화장품', emoji: '💄', count: 0 },
          { id: 'digital', label: '디지털/가전', emoji: '🔌', count: 0 },
          { id: 'kids', label: '유아/아동', emoji: '🧸', count: 0 },
          { id: 'pet', label: '반려동물', emoji: '🐾', count: 0 },
          { id: 'hobby', label: '도서/취미', emoji: '🎨', count: 0 },
          { id: 'etc', label: '기타', emoji: '📦', count: 0 },
        ],
        allowed_domains: [
          'smartstore.naver.com', 'brand.naver.com', 'coupang.com', 'link.coupang.com',
          '11st.co.kr', 'gmarket.co.kr', 'auction.co.kr', 'ssg.com', 'idus.com', 'kakao.com',
          'cafe24.com', 'imweb.me',
        ],
        blocked_domains: [
          'bit.ly', 'bitly.com', 't.co', 'goo.gl', 'is.gd', 'v.gd', 'ow.ly', 'buff.ly',
          'tinyurl.com', 'cutt.ly', 'rebrand.ly', 'shorturl.at', 'han.gl', 'buly.kr', 'me2.do', 'url.kr', 'vo.la',
        ],
        report_reasons: [
          { id: 'scam', label: '사기·먹튀 의심' },
          { id: 'spam', label: '스팸·광고 도배' },
          { id: 'illegal', label: '불법·부적절 링크' },
          { id: 'other', label: '기타' },
        ],
        report_hide_threshold: 3,
      };
    }
    renderCats();
  }

  async function loadStats() {
    try {
      const s = await api('/api/stats', {});
      $('#statStalls').textContent = s.stalls;
      $('#statShops').textContent = s.businesses;
      $('#statToday').textContent = s.new_today;
      $('#apiState').textContent = '서버 연결됨';
    } catch (e) {
      $('#statStalls').textContent = '6';
      $('#statShops').textContent = '1';
      $('#statToday').textContent = '-';
      $('#apiState').textContent = '서버 대기 중';
    }
  }

  async function loadStalls() {
    if (state.loading) return;
    state.loading = true;
    renderSkeleton();
    try {
      const qs = new URLSearchParams();
      if (state.category !== 'all') qs.set('category', state.category);
      if (state.q) qs.set('q', state.q);
      qs.set('sort', state.sort);
      const data = await api('/api/stalls?' + qs.toString(), {});
      state.stalls = data.items || [];
      state.total = data.total || 0;
      const wasOffline = state.offline;
      state.offline = false;
      hideNotice();
      renderStalls();
      if (wasOffline) loadMeta().then(renderCats);
    } catch (e) {
      const serverDown = e.network || [404, 502, 503, 504].includes(e.status);
      if (state.offline || serverDown) {
        state.offline = true;
        state.stalls = offlinePreview();
        state.total = state.stalls.length;
        showNotice(
          '<b>서버 연결 전 미리보기</b> — 지금 보이는 좌판은 예시입니다. ' +
          '회원가입·좌판 등록은 서버 설치(<code>install.sh</code>)가 끝나면 바로 사용할 수 있습니다.',
          'warn'
        );
        renderStalls();
      } else {
        toast(e.message, 'err');
        state.stalls = [];
        state.total = 0;
        renderStalls();
      }
    } finally {
      state.loading = false;
      $$('.skel').forEach((n) => n.remove());
    }
  }

  function offlinePreview() {
    const S = [
      ['craft', '충주 수제 캥거루 가죽 부탄가스 워머, 감성 캠핑 소품 13,900원', 'https://smartstore.naver.com/rubycherrypapa/products/13895626283'],
      ['camping', '뉴질랜드 리얼 양털 러그 90x90 — 겨울 캠핑 감성 49,000원', 'https://smartstore.naver.com/rubycherrypapa/products/13895614242'],
      ['craft', '충주 가죽공방 수제 소가죽 앞치마, 이니셜 각인 가능', 'https://smartstore.naver.com/rubycherrypapa/products/13895634018'],
      ['sports', '방한 자전거·러닝 스포츠 고글 1+1 특가 11,900원', 'https://smartstore.naver.com/rubycherrypapa/products/13762100339'],
      ['camping', '스텐 캠핑컵 4P 세트 + 파우치, 당일 출고', 'https://smartstore.naver.com/rubycherrypapa/products/13762083723'],
      ['living', '현관 자석 방풍커튼 90x210, 외풍 꽉 잡는 겨울 필수품', 'https://smartstore.naver.com/rubycherrypapa/products/13891490231'],
    ];
    return S.map((s, i) => ({
      id: -(i + 1), category: s[0], category_label: categoryLabel(s[0]),
      shout: s[1], url: s[2], platform: '스마트스토어', shop: 'RCJ 루체파파',
      shop_kind: 'system', biz_status: 'seed', clicks: 0, hidden: false,
      report_count: 0, created_at: new Date().toISOString(), mine: false, preview: true,
    })).filter((s) => state.category === 'all' || s.category === state.category)
      .filter((s) => !state.q || (s.shout + s.shop).includes(state.q));
  }

  // ── 렌더 ─────────────────────────────────────
  function renderCats() {
    const rail = $('#catRail');
    const cats = state.meta.categories || [];
    const total = cats.reduce((a, c) => a + (c.count || 0), 0);
    let html = '<button class="cat' + (state.category === 'all' ? ' is-on' : '') + '" data-cat="all">' +
      '🏷️ 전체 <span class="n">' + total + '</span></button>';
    html += cats.map((c) =>
      '<button class="cat' + (state.category === c.id ? ' is-on' : '') + '" data-cat="' + esc(c.id) + '">' +
      esc(c.emoji) + ' ' + esc(c.label) + ' <span class="n">' + (c.count || 0) + '</span></button>'
    ).join('');
    rail.innerHTML = html;
    $$('.cat', rail).forEach((b) => {
      b.onclick = () => {
        state.category = b.dataset.cat;
        renderCats();
        loadStalls();
        window.scrollTo({ top: Math.max(0, rail.offsetTop - 70), behavior: 'smooth' });
      };
    });
  }

  function renderSkeleton() {
    const grid = $('#stallGrid');
    if (state.stalls.length) return;
    grid.innerHTML = Array.from({ length: 6 }).map(() => '<div class="skel"></div>').join('');
    $('#emptyState').hidden = true;
  }

  function badgeHtml(s) {
    if (s.shop_kind === 'system') return '<span class="badge badge-seed">운영자 예시</span>';
    if (s.biz_status === 'verified') return '<span class="badge badge-ok">✔ 국세청 확인</span>';
    if (s.biz_status === 'format_ok') return '<span class="badge badge-wait">✔ 사업자번호 확인</span>';
    return '<span class="badge badge-wait">확인 대기</span>';
  }

  function stallCard(s) {
    const url = safeUrl(s.url);
    const cls = ['stall'];
    if (s.mine) cls.push('is-mine');
    if (s.hidden) cls.push('is-hidden');
    const rep = s.report_count > 0
      ? '<span class="flagreport">🚨 신고 ' + s.report_count + '</span><span>·</span>'
      : '';
    const hiddenTag = s.hidden ? '<span class="chip" style="color:#ffb3a6;border-color:#7a3a30">숨김</span>' : '';
    return (
      '<article class="' + cls.join(' ') + '" data-id="' + s.id + '">' +
        '<div class="stall-body">' +
          '<div class="stall-top">' +
            '<div>' +
              '<div class="shop-line"><span class="shop-name">' + esc(s.shop) + '</span>' + badgeHtml(s) + hiddenTag + '</div>' +
            '</div>' +
            '<span class="chip">' + esc(categoryEmoji(s.category)) + ' ' + esc(s.category_label || categoryLabel(s.category)) + '</span>' +
          '</div>' +
          '<p class="shout">' + esc(s.shout) + '</p>' +
          '<div class="stall-meta">' +
            '<span class="platform">' + esc(s.platform || hostOf(s.url)) + '</span><span>·</span>' +
            '<span>' + esc(fmtWhen(s.created_at)) + '</span><span>·</span>' +
            rep +
            '<span>👣 ' + (s.clicks || 0) + '</span>' +
          '</div>' +
        '</div>' +
        '<div class="stall-foot">' +
          '<button class="report-btn" data-report="' + s.id + '" title="신고하기">🚨 신고</button>' +
          (url
            ? '<a class="enter" href="' + esc(url) + '" target="_blank" rel="noopener noreferrer" data-track="' + s.id + '">상점 입장 →</a>'
            : '<span class="enter" style="opacity:.5;cursor:not-allowed">링크 확인 필요</span>') +
        '</div>' +
      '</article>'
    );
  }

  function renderStalls() {
    const grid = $('#stallGrid');
    const items = state.stalls;
    $$('.skel', grid).forEach((n) => n.remove());
    grid.innerHTML = items.map(stallCard).join('');
    $('#emptyState').hidden = items.length > 0;
    $('#listTitle').textContent =
      (state.category === 'all' ? '전체 좌판' : categoryEmoji(state.category) + ' ' + categoryLabel(state.category)) +
      (state.q ? ' · "' + state.q + '"' : '');
    $('#listCount').textContent = items.length ? items.length + '개' : '';

    $$('[data-track]', grid).forEach((a) => {
      a.addEventListener('click', () => trackClick(a.dataset.track));
    });
    $$('[data-report]', grid).forEach((b) => {
      b.addEventListener('click', () => openReport(b.dataset.report));
    });
  }

  function trackClick(id) {
    if (!id || Number(id) < 0) return;
    try {
      if (navigator.sendBeacon) {
        navigator.sendBeacon(API_BASE + '/api/stalls/' + id + '/click');
      } else {
        fetch(API_BASE + '/api/stalls/' + id + '/click', { method: 'POST', keepalive: true }).catch(() => {});
      }
    } catch (e) { /* 집계 실패는 무시 */ }
  }

  function showNotice(html, kind) {
    const b = $('#noticeBanner');
    b.className = 'banner' + (kind ? ' is-' + kind : '');
    $('#noticeText').innerHTML = html;
    b.hidden = false;
  }
  function hideNotice() { $('#noticeBanner').hidden = true; }

  // ── 공지 ─────────────────────────────────
  function nl2br(text) {
    return String(text == null ? '' : text).replace(/\n/g, '<br>');
  }

  // “오늘 다시 보지 않기” — 날짜(YYYY-MM-DD)와 그날 본 공지 버전을 같이 저장합니다.
  // 날짜가 바뀌거나(내일) 공지가 새로 생기거나 수정되어 버전이 달라지면 다시 보입니다.
  function todayKey() {
    const d = new Date();
    const p = (n) => (n < 10 ? '0' : '') + n;
    return d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate());
  }

  function noticeSnooze() {
    try {
      const raw = localStorage.getItem(LS_NOTICE_SNOOZE);
      const v = raw ? JSON.parse(raw) : null;
      return v && typeof v === 'object' ? v : null;
    } catch (e) { return null; }
  }

  function noticeSnoozedToday() {
    const s = noticeSnooze();
    return !!(s && s.version && s.date === todayKey() && s.version === state.noticeVersion);
  }

  function snoozeNoticesToday() {
    try {
      localStorage.setItem(LS_NOTICE_SNOOZE, JSON.stringify({
        date: todayKey(),
        version: state.noticeVersion,
      }));
    } catch (e) { /* 사생활 보호 모드 등 저장 불가 — 배너만 닫힘 */ }
  }

  function announceTag(first) {
    const isBiz = !!(state.user && state.user.kind === 'business');
    return first.target === 'seller' && isBiz ? '[사장님 공지]' : '[공지]';
  }

  // opts.auto: false 로 부르면 자동 팝업을 건너뜁니다(관리자 공지 등록·수정·삭제 직후 등).
  async function loadNotices(opts) {
    try {
      const data = await api('/api/notices', {});
      state.notices = data.items || [];
      state.noticeVersion = data.version || '';
    } catch (e) {
      state.notices = [];
      state.noticeVersion = '';
    }
    renderAnnounce();
    if (!opts || opts.auto !== false) autoOpenNotices();
  }

  // 공지가 있고 오늘 다시 보지 않기를 누르지 않았다면, 열려 있는 모달이 없을 때만 한 번 자동으로 띄웁니다.
  // (관리자·로그인·좌판등록·신고 등 다른 모달을 덮어쓰지 않도록, 세션당 한 번만)
  function autoOpenNotices() {
    if (state.noticeAutoShown) return;
    if (!state.notices || !state.notices.length) return;
    if (noticeSnoozedToday()) return;
    const root = $('#modalRoot');
    if (root && !root.hidden) return;
    openNotices();
  }

  function renderAnnounce() {
    const list = state.notices || [];
    const bar = $('#announceBar');
    const topBtn = $('#noticeOpenBtn');
    if (!list || !list.length) {
      if (bar) bar.hidden = true;
      if (topBtn) topBtn.hidden = true;
      return;
    }
    const first = list[0];
    $('#announceTag').textContent = '📢 ' + announceTag(first);
    $('#announceTitle').textContent = first.title;
    const more = $('#announceMore');
    more.textContent = list.length > 1 ? '외 ' + (list.length - 1) + '건' : '';
    more.hidden = list.length < 2;
    if (topBtn) topBtn.hidden = false;
    if (bar) bar.hidden = noticeSnoozedToday();
  }

  function openNotices() {
    const list = state.notices || [];
    if (!list.length) {
      toast('지금은 공지가 없습니다.', 'info');
      return;
    }
    state.noticeAutoShown = true;   // 한 번 본 뒤에는 자동 팝업을 다시 띄우지 않습니다.
    const body =
      '<div class="notice-list">' +
        list.map((n) => (
          '<article class="notice-item">' +
            '<div class="notice-item-head">' +
              '<span class="notice-tag-inline' + (n.target === 'seller' ? ' is-seller' : '') + '">' +
                (n.target === 'seller' ? '사장님 공지' : '전체 공지') + '</span>' +
              '<span class="small muted">' + esc(fmtWhen(n.updated_at || n.created_at)) + '</span>' +
            '</div>' +
            '<h4>' + esc(n.title) + '</h4>' +
            '<div class="notice-body">' + nl2br(esc(n.body)) + '</div>' +
          '</article>'
        )).join('') +
      '</div>' +
      '<div class="notice-foot">' +
        '<button class="btn btn-ghost btn-block" id="noticeSnoozeBtn" type="button">오늘 다시 보지 않기</button>' +
        '<button class="btn btn-primary btn-block" type="button" data-close="1">확인</button>' +
      '</div>';

    openModal('📢 공지', body, (root) => {
      root.querySelector('#noticeSnoozeBtn').onclick = () => {
        snoozeNoticesToday();
        closeModal();
        renderAnnounce();
        toast('오늘 하루는 공지를 띄우지 않습니다. 상단 공지 버튼으로 다시 볼 수 있습니다.', 'info');
      };
    });
  }

  // ── 쪽지 (관리자 → 나) ─────────────────────────────────────────────
  function renderMsgArea() {
    const btn = $('#msgOpenBtn');
    if (!btn) return;
    const isBiz = !!(state.user && state.user.kind === 'business');
    btn.hidden = !isBiz;
    const badge = $('#msgBadge');
    if (!badge) return;
    const n = state.msgUnread || 0;
    badge.textContent = n > 99 ? '99+' : String(n);
    badge.hidden = !(isBiz && n > 0);
    btn.title = n > 0 ? '새 쪽지 ' + n + '통이 있습니다' : '내 쪽지함';
  }

  // opts.auto: false 로 부르면 자동 팝업을 건너뜁니다(쪽지 읽음 처리 직후 등).
  async function loadMessages(opts) {
    if (!state.user) {
      state.messages = [];
      state.msgUnread = 0;
      renderMsgArea();
      return;
    }
    try {
      const data = await api('/api/messages', {});
      state.messages = data.items || [];
      state.msgUnread = data.unread_count || 0;
    } catch (e) {
      state.messages = [];
      state.msgUnread = 0;
    }
    renderMsgArea();
    if (!opts || opts.auto !== false) autoOpenMessages();
  }

  // 미읽음 쪽지가 있고 다른 모달이 안 열려 있으면 한 번 자동으로 띄웁니다.
  // (공지 자동 팝업보다 먼저 불러 쪽지가 우선하도록 start() 에서 순서를 잡습니다)
  function autoOpenMessages() {
    if (state.msgAutoShown) return;
    if (!state.msgUnread) return;
    if (!state.messages || !state.messages.length) return;
    const root = $('#modalRoot');
    if (root && !root.hidden) return;
    openMessages();
  }

  function msgCard(m) {
    const unread = !m.read_at;
    return (
      '<article class="msg-item' + (unread ? ' is-unread' : '') + '">' +
        '<div class="msg-head">' +
          '<span class="msg-tag' + (unread ? ' is-new' : '') + '">' + (unread ? '새 쪽지' : '읽음') + '</span>' +
          '<span class="small muted">' + esc(fmtWhen(m.created_at)) + '</span>' +
        '</div>' +
        '<h4>' + esc(m.title) + '</h4>' +
        '<div class="msg-body">' + nl2br(esc(m.body)) + '</div>' +
        (unread
          ? '<div class="msg-acts"><button class="btn btn-primary btn-sm" type="button" data-msg-read="' + m.id + '">확인 (읽음 처리)</button></div>'
          : '') +
      '</article>'
    );
  }

  function openMessages() {
    const items = state.messages || [];
    if (!items.length) {
      toast('받은 쪽지가 없습니다.', 'info');
      renderMsgArea();
      return;
    }
    state.msgAutoShown = true;   // 한 번 본 뒤에는 자동 팝업을 다시 띄우지 않습니다.
    const unread = items.filter((m) => !m.read_at).length;
    const body =
      '<p class="small muted" style="margin:-2px 0 10px">' +
        (unread
          ? '새 쪽지 <b style="color:var(--amber)">' + unread + '</b>통이 있습니다. 확인을 누르면 읽음으로 바뀝니다.'
          : '받은 쪽지 ' + items.length + '통 · 모두 읽었습니다.') +
      '</p>' +
      '<div class="msg-list">' + items.map(msgCard).join('') + '</div>' +
      '<div class="notice-foot">' +
        '<button class="btn btn-primary btn-block" type="button" id="msgClose">확인</button>' +
      '</div>';

    openModal('✉️ 내 쪽지함', body, (root) => {
      root.querySelectorAll('[data-msg-read]').forEach((b) => {
        b.onclick = () => markMessageRead(Number(b.dataset.msgRead));
      });
      const closeBtn = root.querySelector('#msgClose');
      if (closeBtn) closeBtn.onclick = () => { closeModal(); renderMsgArea(); };
    });
  }

  async function markMessageRead(id) {
    try {
      const data = await api('/api/messages/' + id + '/read', { method: 'POST' });
      const m = (state.messages || []).find((x) => x.id === id);
      if (m && data.message) {
        m.read_at = data.message.read_at;
        m.read = true;
      }
      state.msgUnread = (state.messages || []).filter((x) => !x.read_at).length;
      renderMsgArea();
      if (state.msgUnread === 0) {
        closeModal();
        toast('쪽지를 모두 확인했습니다.', 'ok');
      } else {
        openMessages();
      }
    } catch (e) {
      toast(e.message, 'err');
    }
  }

  // ── 로그인 상태 ─────────────────────────────────────────────────────────
  function renderAuthArea() {
    const u = state.user;
    const isBiz = !!(u && u.kind === 'business');
    $('#loginBtn').hidden = !!u;
    $('#whoBox').hidden = !u;
    $('#newStallBtn').hidden = !isBiz;
    $('#myStallsBtn').hidden = !isBiz;
    if (u) {
      $('#whoName').textContent = (isBiz ? '🏪 ' : '🙋 ') + u.name;
      $('#whoName').title = isBiz
        ? (u.biz_detail || '사업자 회원')
        : '개인 회원';
    }
    if (!isBiz) $('#myArea').hidden = true;
    renderMsgArea();
  }

  async function loadMe() {
    try {
      const t = localStorage.getItem(LS_TOKEN);
      if (!t) { state.token = null; state.user = null; return; }
      state.token = t;
      const data = await api('/api/auth/me', {});
      if (data.user) {
        state.user = data.user;
      } else {
        state.token = null; state.user = null;
        localStorage.removeItem(LS_TOKEN);
      }
    } catch (e) {
      if (e.status === 401) { state.token = null; state.user = null; localStorage.removeItem(LS_TOKEN); }
    }
  }

  async function loadMine() {
    if (!state.user || state.user.kind !== 'business') { $('#myArea').hidden = true; return; }
    try {
      const data = await api('/api/me/stalls', {});
      const items = data.items || [];
      $('#myArea').hidden = false;
      $('#myHint').innerHTML = '총 ' + items.length + '개 · 좌판은 계정당 ' +
        (state.meta ? state.meta.max_stalls_per_user || 3 : 3) + '개까지 올릴 수 있습니다. ' +
        '신고가 3건 쌓이면 자동으로 숨겨지고, 수정하면 다시 노출됩니다.';
      $('#myList').innerHTML = items.map(myRow).join('') ||
        '<p class="muted small">아직 올린 좌판이 없습니다. “＋ 새 좌판”으로 첫 좌판을 열어 보세요.</p>';
      $$('[data-edit]').forEach((b) => {
        b.onclick = () => openStallForm(items.find((s) => String(s.id) === b.dataset.edit));
      });
      $$('[data-del]').forEach((b) => {
        b.onclick = () => confirmDelete(items.find((s) => String(s.id) === b.dataset.del));
      });
    } catch (e) {
      $('#myArea').hidden = false;
      $('#myList').innerHTML = '<p class="muted small">' + esc(e.message) + '</p>';
    }
  }

  function myRow(s) {
    return (
      '<div class="my-row' + (s.hidden ? ' is-hidden' : '') + '">' +
        '<div class="info">' +
          '<div class="t">' + esc(s.shout) + '</div>' +
          '<div class="m">' + esc(s.category_label) + ' · ' + esc(s.platform || '') + ' · 👣 ' + s.clicks +
            (s.hidden ? ' · <b style="color:#ffb3a6">신고 누적으로 숨김</b>' : '') +
            (s.report_count ? ' · 신고 ' + s.report_count + '건' : '') +
          '</div>' +
          '<div class="m">' + esc(s.url) + '</div>' +
        '</div>' +
        '<div class="acts">' +
          '<a class="btn btn-ghost btn-sm" href="' + esc(safeUrl(s.url)) + '" target="_blank" rel="noopener noreferrer">보기</a>' +
          '<button class="btn btn-ghost btn-sm" data-edit="' + s.id + '">수정</button>' +
          '<button class="btn btn-danger btn-sm" data-del="' + s.id + '">삭제</button>' +
        '</div>' +
      '</div>'
    );
  }

  // ── 모달 ─────────────────────────────────────
  function openModal(title, bodyHtml, onMount) {
    $('#modalTitle').textContent = title;
    $('#modalBody').innerHTML = bodyHtml;
    $('#modalRoot').hidden = false;
    document.body.style.overflow = 'hidden';
    if (onMount) onMount($('#modalBody'));
  }

  function closeModal() {
    $('#modalRoot').hidden = true;
    document.body.style.overflow = '';
  }

  document.addEventListener('click', (e) => {
    if (e.target.dataset && e.target.dataset.close) closeModal();
  });
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && !$('#modalRoot').hidden) closeModal();
  });

  // ── 가입 / 로그인 ────────────────────────────
  function openAuth(kind, mode) {
    kind = kind || 'business';
    mode = mode || 'register';
    const body =
      '<div class="tabs" id="kindTabs">' +
        '<button class="tab' + (kind === 'business' ? ' is-on' : '') + '" data-kind="business">🏪 사업자</button>' +
        '<button class="tab' + (kind === 'personal' ? ' is-on' : '') + '" data-kind="personal">🙋 개인 고객</button>' +
      '</div>' +
      '<div class="tabs sub" id="modeTabs">' +
        '<button class="tab' + (mode === 'register' ? ' is-on' : '') + '" data-mode="register">가입</button>' +
        '<button class="tab' + (mode === 'login' ? ' is-on' : '') + '" data-mode="login">로그인</button>' +
      '</div>' +
      '<div id="authForm"></div>';

    openModal(mode === 'login' ? '로그인' : '좌판 열기', body, (root) => {
      const renderForm = () => {
        const isBiz = kind === 'business';
        const isReg = mode === 'register';
        let html = '<div id="authMsg"></div>';
        html += '<form id="authF" novalidate>';
        if (isBiz) {
          if (isReg) {
            html +=
              '<div class="field"><label for="fShop">상호명</label>' +
              '<input id="fShop" name="shop_name" maxlength="40" placeholder="예) RCJ 루체파파" autocomplete="organization"></div>' +
              '<div class="field"><label for="fBiz">사업자등록번호 (10자리)</label>' +
              '<input id="fBiz" name="biz_no" inputmode="numeric" maxlength="12" placeholder="123-45-67891" autocomplete="off">' +
              '<div class="hint" id="bizHint">국세청 사업자 상태조회로 확인합니다. 숫자만 넣어도 됩니다.</div></div>';
          } else {
            html +=
              '<div class="field"><label for="fBiz">사업자등록번호</label>' +
              '<input id="fBiz" name="biz_no" inputmode="numeric" maxlength="12" placeholder="123-45-67891" autocomplete="username"></div>';
          }
        } else {
          if (isReg) {
            html +=
              '<div class="field"><label for="fName">표시 이름 (선택)</label>' +
              '<input id="fName" name="shop_name" maxlength="20" placeholder="예) 캠핑러버" autocomplete="nickname"></div>';
          }
          html +=
            '<div class="field"><label for="fPhone">휴대폰 번호</label>' +
            '<input id="fPhone" name="phone" inputmode="tel" maxlength="18" placeholder="010-1234-5678" autocomplete="tel"></div>';
        }
        html +=
          '<div class="field"><label for="fPw">비밀번호 ' + (isReg ? '(6자 이상)' : '') + '</label>' +
          '<input id="fPw" name="password" type="password" maxlength="128" ' +
          (isReg ? 'autocomplete="new-password"' : 'autocomplete="current-password"') + ' placeholder="••••••"></div>';
        if (isReg) {
          html +=
            '<div class="field"><label for="fPw2">비밀번호 확인</label>' +
            '<input id="fPw2" name="password2" type="password" maxlength="128" autocomplete="new-password" placeholder="••••••"></div>';
        }
        html += '<button class="btn btn-primary btn-block" id="authSubmit" type="submit">' +
          (isReg ? (isBiz ? '사업자 인증하고 좌판 열기' : '가입하고 둘러보기') : '로그인') + '</button>';
        html += '</form>';
        html += '<p class="switcher">' + (isReg ? '이미 계정이 있으신가요? ' : '처음이신가요? ') +
          '<button type="button" id="switchMode">' + (isReg ? '로그인' : '가입하기') + '</button></p>';
        if (isBiz && isReg) {
          html += '<p class="switcher muted small">사업자 인증: 국세청 사업자 상태조회 + 사업자번호 체크섬 검증</p>';
        }

        root.querySelector('#authForm').innerHTML = html;

        root.querySelectorAll('#kindTabs .tab').forEach((t) => {
          t.onclick = () => { kind = t.dataset.kind; openAuth(kind, mode); };
        });
        root.querySelectorAll('#modeTabs .tab').forEach((t) => {
          t.onclick = () => { mode = t.dataset.mode; openAuth(kind, mode); };
        });
        root.querySelector('#switchMode').onclick = () => {
          mode = mode === 'register' ? 'login' : 'register';
          openAuth(kind, mode);
        };

        const form = root.querySelector('#authF');
        const msg = root.querySelector('#authMsg');
        const bizInput = root.querySelector('#fBiz');
        if (bizInput && mode === 'register') {
          let timer = null;
          bizInput.addEventListener('input', () => {
            const digits = bizInput.value.replace(/\D/g, '');
            const hint = root.querySelector('#bizHint');
            if (digits.length === 10) {
              clearTimeout(timer);
              timer = setTimeout(async () => {
                try {
                  const r = await api('/api/biz/check', { method: 'POST', body: { biz_no: digits } });
                  hint.innerHTML = r.ok
                    ? '✔ ' + esc(r.detail)
                    : '✖ ' + esc(r.detail);
                  hint.style.color = r.ok ? 'var(--green)' : 'var(--red)';
                } catch (e) { /* 무시 */ }
              }, 350);
            } else if (hint) {
              hint.textContent = '국세청 사업자 상태조회로 확인합니다. 숫자만 넣어도 됩니다.';
              hint.style.color = '';
            }
          });
        }

        form.onsubmit = async (ev) => {
          ev.preventDefault();
          msg.innerHTML = '';
          const fd = new FormData(form);
          const pw = String(fd.get('password') || '');
          if (mode === 'register' && pw !== String(fd.get('password2') || '')) {
            msg.innerHTML = '<div class="form-msg err">비밀번호 확인이 일치하지 않습니다.</div>';
            return;
          }
          const payload = { kind: kind, password: pw };
          if (kind === 'business') {
            payload.biz_no = String(fd.get('biz_no') || '');
            if (mode === 'register') payload.shop_name = String(fd.get('shop_name') || '');
          } else {
            payload.phone = String(fd.get('phone') || '');
            if (mode === 'register') payload.shop_name = String(fd.get('shop_name') || '');
          }
          const btn = root.querySelector('#authSubmit');
          btn.disabled = true;
          btn.textContent = '처리 중…';
          try {
            const path = mode === 'register' ? '/api/auth/register' : '/api/auth/login';
            const data = await api(path, { method: 'POST', body: payload });
            state.token = data.token;
            state.user = data.user;
            localStorage.setItem(LS_TOKEN, data.token);
            closeModal();
            renderAuthArea();
            state.msgAutoShown = false;
            await loadMessages();   // 미읽음 쪽지가 있으면 공지보다 먼저 팝업
            await loadNotices();
            toast(mode === 'register' ? '가입 완료! 좌판을 열어 보세요.' : '로그인했습니다.', 'ok');
            if (state.user.kind === 'business') {
              await loadMine();
              if (mode === 'register') openStallForm(null);
            }
            await loadStalls();
          } catch (e) {
            msg.innerHTML = '<div class="form-msg err">' + esc(e.message) + '</div>';
            btn.disabled = false;
            btn.textContent = mode === 'register' ? '다시 시도' : '로그인';
          }
        };
      };
      renderForm();
    });
  }

  // ── 좌판 등록 / 수정 ─────────────────────────
  function openStallForm(stall) {
    if (!state.user || state.user.kind !== 'business') {
      openAuth('business', 'login');
      return;
    }
    const editing = !!stall;
    const cats = (state.meta && state.meta.categories) || [];
    const body =
      '<div id="stallMsg"></div>' +
      '<form id="stallF" novalidate>' +
        '<div class="field">' +
          '<label for="sCat">카테고리</label>' +
          '<select id="sCat">' +
            '<option value="">자동 분류 (문구·링크로 알아서)</option>' +
            cats.map((c) => '<option value="' + esc(c.id) + '"' +
              (stall && stall.category === c.id ? ' selected' : '') + '>' +
              esc(c.emoji) + ' ' + esc(c.label) + '</option>').join('') +
          '</select>' +
          '<div class="hint" id="sCatHint">고르지 않으면 홍보 문구와 링크를 보고 자동으로 분류합니다.</div>' +
        '</div>' +
        '<div class="field">' +
          '<label for="sShout">한 줄 홍보 문구 <span class="counter"><span id="shoutLen">0</span>/80</span></label>' +
          '<textarea id="sShout" maxlength="80" placeholder="예) 충주 수제 캥거루 가죽 워머, 겨울 캠핑 필수템 13,900원">' +
            (stall ? esc(stall.shout) : '') + '</textarea>' +
        '</div>' +
        '<div class="field">' +
          '<label for="sUrl">스토어 링크</label>' +
          '<input id="sUrl" placeholder="https://내스토어.cafe24.com/product/1 · https://내브랜드.co.kr" ' +
            'value="' + (stall ? esc(stall.url) : '') + '" autocomplete="off">' +
          '<div class="hint" id="sUrlHint">' + URL_HINT + '</div>' +
          '<div class="domain-list">' +
            ['스마트스토어', '쿠팡', '11번가', 'G마켓', '옥션', 'SSG', 'IDUS', '카카오쇼핑', '카페24', '아임웹', '자사몰'].map((n) => '<span>' + n + '</span>').join('') +
          '</div>' +
        '</div>' +
        '<button class="btn btn-primary btn-block" id="stallSubmit" type="submit">' +
          (editing ? '좌판 수정 저장' : '좌판 올리기') + '</button>' +
      '</form>';

    openModal(editing ? '좌판 수정' : '좌판 올리기', body, (root) => {
      const shout = root.querySelector('#sShout');
      const url = root.querySelector('#sUrl');
      const cat = root.querySelector('#sCat');
      const catHint = root.querySelector('#sCatHint');
      const urlHint = root.querySelector('#sUrlHint');
      const len = root.querySelector('#shoutLen');
      const msg = root.querySelector('#stallMsg');

      const syncLen = () => { len.textContent = shout.value.length; };
      syncLen();
      shout.addEventListener('input', () => { syncLen(); catHint.textContent = autoHint(); });
      url.addEventListener('input', () => {
        catHint.textContent = autoHint();
        const v = url.value.trim();
        if (!v) { urlHint.textContent = URL_HINT; urlHint.style.color = ''; return; }
        const check = checkStoreUrl(v);
        if (check.ok) {
          urlHint.textContent = '✔ 등록 가능한 링크입니다. (' + platformOfHost(check.host) + ')';
          urlHint.style.color = 'var(--green)';
        } else {
          urlHint.textContent = '✖ ' + (hostOf(v) || '이 주소') + ' — ' + check.msg;
          urlHint.style.color = 'var(--red)';
        }
      });

      function autoHint() {
        if (cat.value) return '선택한 카테고리로 저장됩니다.';
        const guess = suggestCategory(shout.value + ' ' + url.value);
        return '자동 분류 예상: ' + categoryEmoji(guess) + ' ' + categoryLabel(guess);
      }
      catHint.textContent = autoHint();

      root.querySelector('#stallF').onsubmit = async (ev) => {
        ev.preventDefault();
        msg.innerHTML = '';
        const v = url.value.trim();
        if (!v) { msg.innerHTML = '<div class="form-msg err">스토어 링크를 입력해 주세요.</div>'; return; }
        const check = checkStoreUrl(v);
        if (!check.ok) {
          msg.innerHTML = '<div class="form-msg err">등록할 수 없는 링크입니다. ' + esc(check.msg) + '</div>';
          return;
        }
        if (shout.value.trim().length < 2) {
          msg.innerHTML = '<div class="form-msg err">홍보 문구를 2자 이상 적어 주세요.</div>';
          return;
        }
        const btn = root.querySelector('#stallSubmit');
        btn.disabled = true;
        btn.textContent = '저장 중…';
        try {
          const payload = { category: cat.value || null, shout: shout.value.trim(), url: v };
          if (editing) {
            await api('/api/stalls/' + stall.id, { method: 'PATCH', body: payload });
          } else {
            const res = await api('/api/stalls', { method: 'POST', body: payload });
            if (res.auto_category) {
              toast('카테고리 자동 분류: ' + categoryLabel(res.stall.category), 'info');
            }
          }
          closeModal();
          toast(editing ? '좌판을 수정했습니다.' : '좌판을 올렸습니다!', 'ok');
          await Promise.all([loadStalls(), loadMeta(), loadMine(), loadStats()]);
          renderCats();
        } catch (e) {
          msg.innerHTML = '<div class="form-msg err">' + esc(e.message) + '</div>';
          btn.disabled = false;
          btn.textContent = editing ? '좌판 수정 저장' : '좌판 올리기';
        }
      };
    });
  }

  function confirmDelete(stall) {
    if (!stall) return;
    openModal('좌판 삭제', (
      '<div class="form-msg info">“' + esc(stall.shout) + '” 좌판을 삭제할까요?<br>삭제하면 되돌릴 수 없습니다.</div>' +
      '<div style="display:flex;gap:8px;margin-top:14px">' +
        '<button class="btn btn-ghost btn-block" data-close="1">취소</button>' +
        '<button class="btn btn-danger btn-block" id="delOk">삭제</button>' +
      '</div>'
    ), (root) => {
      root.querySelector('#delOk').onclick = async () => {
        try {
          await api('/api/stalls/' + stall.id, { method: 'DELETE' });
          closeModal();
          toast('좌판을 삭제했습니다.', 'ok');
          await Promise.all([loadStalls(), loadMeta(), loadMine(), loadStats()]);
          renderCats();
        } catch (e) { toast(e.message, 'err'); }
      };
    });
  }

  // ── 신고 ─────────────────────────────────────
  function openReport(stallId) {
    const reasons = (state.meta && state.meta.report_reasons) || [
      { id: 'scam', label: '사기·먹튀 의심' }, { id: 'spam', label: '스팸·광고 도배' },
      { id: 'illegal', label: '불법·부적절 링크' }, { id: 'other', label: '기타' },
    ];
    state.reportReason = 'scam';
    const body =
      '<div id="repMsg"></div>' +
      '<p class="muted small" style="margin-bottom:10px">신고가 ' +
        ((state.meta && state.meta.report_hide_threshold) || 3) +
        '건 쌓이면 이 좌판은 자동으로 숨김 처리됩니다.</p>' +
      '<div class="reasons" id="reasonList">' +
        reasons.map((r) => '<button type="button" class="reason' + (r.id === 'scam' ? ' is-on' : '') +
          '" data-reason="' + esc(r.id) + '"><span class="dot"></span><span class="lbl">' + esc(r.label) + '</span></button>').join('') +
      '</div>' +
      '<div class="field" style="margin-top:13px"><label for="repDetail">자세한 내용 (선택)</label>' +
      '<textarea id="repDetail" maxlength="300" placeholder="예) 입금했는데 물건을 보내지 않고 연락이 끊겼습니다."></textarea></div>' +
      '<button class="btn btn-danger btn-block" id="repSubmit">신고 접수</button>';

    openModal('🚨 좌판 신고', body, (root) => {
      root.querySelectorAll('.reason').forEach((b) => {
        b.onclick = () => {
          state.reportReason = b.dataset.reason;
          root.querySelectorAll('.reason').forEach((x) => x.classList.toggle('is-on', x === b));
        };
      });
      root.querySelector('#repSubmit').onclick = async () => {
        const msg = root.querySelector('#repMsg');
        const btn = root.querySelector('#repSubmit');
        btn.disabled = true;
        btn.textContent = '접수 중…';
        try {
          const res = await api('/api/stalls/' + stallId + '/report', {
            method: 'POST',
            body: { reason: state.reportReason, detail: root.querySelector('#repDetail').value.trim() },
          });
          closeModal();
          toast(res.message || '신고가 접수되었습니다.', 'ok');
          await loadStalls();
        } catch (e) {
          msg.innerHTML = '<div class="form-msg err">' + esc(e.message) + '</div>';
          btn.disabled = false;
          btn.textContent = '신고 접수';
        }
      };
    });
  }

  // ── 관리자 ──────────────────────────────────
  function adminTabs(active) {
    return (
      '<div class="admin-tabs">' +
        '<button class="atab' + (active === 'reports' ? ' is-on' : '') + '" data-atab="reports" type="button">🚨 신고</button>' +
        '<button class="atab' + (active === 'stalls' ? ' is-on' : '') + '" data-atab="stalls" type="button">🏪 좌판 관리</button>' +
        '<button class="atab' + (active === 'sellers' ? ' is-on' : '') + '" data-atab="sellers" type="button">👥 입점 사업자</button>' +
        '<button class="atab' + (active === 'notices' ? ' is-on' : '') + '" data-atab="notices" type="button">📢 공지 관리</button>' +
        '<button class="atab' + (active === 'stats' ? ' is-on' : '') + '" data-atab="stats" type="button">📊 방문통계</button>' +
        '<button class="btn btn-ghost btn-sm" id="adminOut" type="button">관리자 나가기</button>' +
      '</div>'
    );
  }

  function bindAdminTabs(root) {
    root.querySelectorAll('[data-atab]').forEach((b) => {
      b.onclick = () => renderAdmin(b.dataset.atab);
    });
    const out = root.querySelector('#adminOut');
    if (out) {
      out.onclick = () => {
        state.adminPin = '';
        state.adminTab = 'reports';
        state.stallQ = '';
        state.stallStatus = 'all';
        state.stallUser = null;
        closeModal();
        toast('관리자 모드에서 나왔습니다.', 'info');
      };
    }
  }

  function openAdmin() {
    if (state.adminPin) return renderAdmin();
    openModal('관리자 모드', (
      '<div class="form-msg info">서버에 설정된 <b>ADMIN_PIN</b> 을 입력해 주세요. 신고 목록 확인·처리, <b>전체 좌판 조회·숨김/해제·삭제</b>, 공지 등록, 방문통계 확인, <b>입점 사업자 목록·개별 쪽지</b> 발송을 할 수 있습니다.</div>' +
      '<div class="field"><label for="pin">관리자 PIN</label>' +
      '<input id="pin" type="password" inputmode="numeric" autocomplete="off" placeholder="••••"></div>' +
      '<div id="adminMsg"></div>' +
      '<button class="btn btn-primary btn-block" id="pinOk">관리자로 들어가기</button>'
    ), (root) => {
      const go = async () => {
        const pin = root.querySelector('#pin').value.trim();
        const msg = root.querySelector('#adminMsg');
        if (!pin) { msg.innerHTML = '<div class="form-msg err">PIN 을 입력해 주세요.</div>'; return; }
        try {
          await api('/api/admin/login', { method: 'POST', adminPin: pin });
          state.adminPin = pin;
          state.adminTab = 'reports';
          state.noticeEditingId = null;
          renderAdmin('reports');
        } catch (e) {
          msg.innerHTML = '<div class="form-msg err">' + esc(e.message) + '</div>';
        }
      };
      root.querySelector('#pinOk').onclick = go;
      root.querySelector('#pin').addEventListener('keydown', (e) => { if (e.key === 'Enter') go(); });
    });
  }

  async function renderAdmin(tab) {
    if (tab) state.adminTab = tab;
    if (state.adminTab === 'stalls') return renderAdminStalls();
    if (state.adminTab === 'sellers') return renderAdminSellers();
    if (state.adminTab === 'notices') return renderAdminNotices();
    if (state.adminTab === 'stats') return renderAdminStats();
    state.adminTab = 'reports';
    return renderAdminReports();
  }

  // ── 관리자 · 방문통계 ────────────────────────
  function vBar(pv, max) {
    const pct = max > 0 ? Math.max(pv > 0 ? 3 : 0, Math.round((pv / max) * 100)) : 0;
    return '<span class="vbar"><span class="vbar-fill" style="width:' + pct + '%"></span></span>';
  }

  async function renderAdminStats() {
    openModal('관리자 모드', '<p class="muted small">방문통계를 불러오는 중…</p>');
    try {
      const data = await api('/api/admin/stats', { adminPin: state.adminPin });
      const today = data.today || {};
      const yest = data.yesterday || {};
      const tot = data.totals || {};
      const days = data.days || [];
      const tUv = today.uv || 0, tPv = today.pv || 0;
      const yUv = yest.uv || 0, yPv = yest.pv || 0;
      const diff = tPv - yPv;
      const diffTxt = diff === 0 ? '±0' : (diff > 0 ? '▲ +' + diff : '▼ ' + diff);
      const diffCls = diff > 0 ? 'up' : (diff < 0 ? 'down' : 'flat');
      const maxPv = days.reduce((m, d) => Math.max(m, d.pv || 0), 0);

      const cards =
        '<div class="vstats">' +
          '<div class="vcard"><span class="vlabel">오늘 순방문자 (UV)</span>' +
            '<b class="vnum">' + tUv + '</b><span class="vsub">' + esc(today.date || '') + ' KST</span></div>' +
          '<div class="vcard"><span class="vlabel">오늘 조회수 (PV)</span>' +
            '<b class="vnum">' + tPv + '</b><span class="vsub">페이지 열람 1회 = 1</span></div>' +
          '<div class="vcard"><span class="vlabel">어제 대비 (PV)</span>' +
            '<b class="vnum ' + diffCls + '">' + diffTxt + '</b>' +
            '<span class="vsub">어제 UV ' + yUv + ' · PV ' + yPv + '</span></div>' +
          '<div class="vcard"><span class="vlabel">누적 좌판 클릭</span>' +
            '<b class="vnum">' + (tot.total_clicks || 0) + '</b>' +
            '<span class="vsub">누적 UV ' + (tot.total_uv_sum || 0) + ' · PV ' + (tot.total_pv_sum || 0) + '</span></div>' +
        '</div>';

      const tableRows = days.map((d, i) => (
        '<tr' + (i === 0 ? ' class="is-today"' : '') + '>' +
          '<td class="vd">' + esc(String(d.date || '').slice(5)) +
            (i === 0 ? ' <span class="vtoday">오늘</span>' : '') + '</td>' +
          '<td class="vn">' + (d.uv || 0) + '</td>' +
          '<td class="vn">' + (d.pv || 0) + '</td>' +
          '<td class="vb">' + vBar(d.pv || 0, maxPv) + '</td>' +
        '</tr>'
      )).join('');

      const table =
        '<div class="vtable-wrap">' +
          '<div class="vtable-head">' +
            '<span class="section-mini">최근 ' + (days.length || 14) + '일 일별 방문</span>' +
            '<button class="btn btn-ghost btn-sm" id="vRefresh" type="button">↻ 새로고침</button>' +
          '</div>' +
          '<table class="vtable">' +
            '<thead><tr><th>날짜</th><th class="vn">순방문자</th><th class="vn">조회수</th><th class="vb">추이</th></tr></thead>' +
            '<tbody>' + tableRows + '</tbody>' +
          '</table>' +
          '<p class="muted small" style="margin-top:8px">UV 는 같은 IP 를 하루 한 명으로, PV 는 화면을 열 때마다 1회로 셉니다. ' +
            'IP 원문은 저장하지 않고 날짜별 해시로만 기록합니다.</p>' +
        '</div>';

      const totals =
        '<p class="small muted" style="margin:12px 0 0">좌판 <b>' + (tot.stalls || 0) + '</b>개 · ' +
          '사업자 <b>' + (tot.businesses || 0) + '</b>명 · 개인 <b>' + (tot.personals || 0) + '</b>명</p>';

      const empty = !tUv && !tPv && maxPv === 0
        ? '<div class="form-msg info" style="margin-top:12px">아직 방문 기록이 없습니다. 손님이 화면을 열면 여기에 쌓입니다.</div>'
        : '';

      openModal('관리자 모드',
        adminTabs('stats') + cards + table + totals + empty,
        (root) => {
          bindAdminTabs(root);
          const rf = root.querySelector('#vRefresh');
          if (rf) rf.onclick = () => renderAdmin('stats');
        }
      );
    } catch (e) {
      openModal('관리자 모드', adminTabs('stats') + '<div class="form-msg err">' + esc(e.message) + '</div>', bindAdminTabs);
    }
  }

  // 방문 기록 — 페이지 부팅 시 백그라운드로 1회, 실패해도 화면엔 영향 없음
  function pingVisit() {
    if (!API_BASE) return;
    try {
      fetch(API_BASE + '/api/visit', { method: 'POST', keepalive: true, cache: 'no-store' }).catch(() => {});
    } catch (e) { /* 조용히 무시 */ }
  }

  async function renderAdminReports() {
    openModal('관리자 모드', '<p class="muted small">신고 목록을 불러오는 중…</p>');
    try {
      const data = await api('/api/admin/reports?status=open', { adminPin: state.adminPin });
      const items = data.items || [];
      const head = adminTabs('reports') +
        '<p class="small muted" style="margin:0 0 12px">미처리 신고 <b style="color:var(--amber)">' + items.length + '</b>건</p>';
      const list = items.length ? items.map((r) => (
        '<div class="admin-report">' +
          '<div class="top">' +
            '<span class="r-reason">' + esc(reasonLabel(r.reason)) + '</span>' +
            '<span class="small muted">#' + r.stall_id + ' · ' + esc(fmtWhen(r.created_at)) + (r.stall.hidden ? ' · 숨김중' : '') + '</span>' +
          '</div>' +
          '<div class="r-shout"><b>' + esc(r.stall.shop || '') + '</b> — ' + esc(r.stall.shout) + '</div>' +
          '<div class="r-url">' + esc(r.stall.url) + '</div>' +
          (r.detail ? '<div class="small" style="margin-top:6px;color:#ffc5bb">“' + esc(r.detail) + '”</div>' : '') +
          '<div class="acts">' +
            '<button class="btn btn-danger btn-sm" data-adm-del="' + r.stall_id + '">좌판 삭제</button>' +
            (r.stall.hidden ? '<button class="btn btn-ghost btn-sm" data-adm-restore="' + r.stall_id + '">노출 복구</button>' : '') +
            '<button class="btn btn-ghost btn-sm" data-adm-resolve="' + r.id + '">신고 처리</button>' +
            '<a class="btn btn-ghost btn-sm" href="' + esc(safeUrl(r.stall.url)) + '" target="_blank" rel="noopener noreferrer">링크 확인</a>' +
          '</div>' +
        '</div>'
      )).join('') : '<p class="muted small">미처리 신고가 없습니다. 깨끗하네요.</p>';

      openModal('관리자 모드', head + list, (root) => {
        bindAdminTabs(root);
        root.querySelectorAll('[data-adm-del]').forEach((b) => {
          b.onclick = async () => {
            if (!confirm('좌판 #' + b.dataset.admDel + ' 을(를) 삭제할까요?')) return;
            try {
              await api('/api/admin/stalls/' + b.dataset.admDel, { method: 'DELETE', adminPin: state.adminPin });
              toast('삭제했습니다.', 'ok');
              await Promise.all([loadStalls(), loadMeta(), renderAdmin()]);
              renderCats();
            } catch (e) { toast(e.message, 'err'); }
          };
        });
        root.querySelectorAll('[data-adm-restore]').forEach((b) => {
          b.onclick = async () => {
            try {
              await api('/api/admin/stalls/' + b.dataset.admRestore + '/restore', { method: 'POST', adminPin: state.adminPin });
              toast('다시 노출했습니다.', 'ok');
              await Promise.all([loadStalls(), loadMeta(), renderAdmin()]);
              renderCats();
            } catch (e) { toast(e.message, 'err'); }
          };
        });
        root.querySelectorAll('[data-adm-resolve]').forEach((b) => {
          b.onclick = async () => {
            try {
              await api('/api/admin/reports/' + b.dataset.admResolve + '/resolve', { method: 'POST', adminPin: state.adminPin });
              toast('신고를 처리했습니다.', 'ok');
              renderAdmin();
            } catch (e) { toast(e.message, 'err'); }
          };
        });
      });
    } catch (e) {
      openModal('관리자 모드', '<div class="form-msg err">' + esc(e.message) + '</div>');
    }
  }

  // ── 관리자 · 좌판 관리 (신고와 무관하게 전체 좌판 숨김·해제·삭제) ──
  function stallQuery() {
    const qs = new URLSearchParams();
    qs.set('status', state.stallStatus || 'all');
    qs.set('limit', '300');
    if (state.stallUser && state.stallUser.id) qs.set('user_id', String(state.stallUser.id));
    const q = (state.stallQ || '').trim();
    if (q) qs.set('q', q);
    return qs.toString();
  }

  function stallFilterChip(id, label, n) {
    return '<button class="sfilter' + (state.stallStatus === id ? ' is-on' : '') + '" data-sfilter="' + id + '" type="button">' +
      label + (n == null ? '' : ' <b>' + n + '</b>') + '</button>';
  }

  function adminStallRow(s, legacy) {
    const hidden = !!s.hidden;
    const url = safeUrl(s.url);
    return (
      '<article class="stall-row' + (hidden ? ' is-hidden' : '') + '">' +
        '<div class="sr-top">' +
          '<span class="sr-state ' + (hidden ? 'off' : 'on') + '">' + (hidden ? '숨김' : '노출중') + '</span>' +
          '<span class="small muted sr-id">#' + s.id + ' · ' + esc(s.category_label || '') + '</span>' +
        '</div>' +
        '<div class="sr-title">' + esc(s.title || s.shout || '(제목 없음)') + '</div>' +
        '<div class="sr-meta">' +
          '<span class="sr-shop">🏪 ' + esc(s.seller_name || s.shop || '알 수 없는 상점') + '</span>' +
          (url
            ? '<a class="sr-url" href="' + esc(url) + '" target="_blank" rel="noopener noreferrer">' + esc(hostOf(s.url)) + ' ↗</a>'
            : '<span class="sr-url">' + esc(s.url) + '</span>') +
        '</div>' +
        '<div class="sr-stats small muted">👣 클릭 ' + (s.clicks || 0) + ' · 🚨 신고 ' + (s.reports || s.report_count || 0) +
          ' · ' + esc(String(s.created_at || '').slice(0, 10)) + '</div>' +
        '<div class="sr-acts">' +
          (hidden
            ? '<button class="btn btn-primary btn-sm" data-stall-restore="' + s.id + '" type="button">👁️ 숨김 해제</button>'
            : (legacy ? '' : '<button class="btn btn-ghost btn-sm" data-stall-hide="' + s.id + '" type="button">🙈 숨김</button>')) +
          '<button class="btn btn-danger btn-sm" data-stall-del="' + s.id + '" type="button">🗑️ 삭제</button>' +
        '</div>' +
      '</article>'
    );
  }

  // 숨김·해제·삭제 뒤 — 관리자 목록과 메인 좌판 목록을 함께 갱신합니다.
  async function afterStallChange() {
    renderAdminStalls();
    try { await Promise.all([loadStalls(), loadMeta()]); renderCats(); } catch (e) { /* 화면은 그대로 */ }
  }

  async function renderAdminStalls(keepFocus) {
    openModal('관리자 모드', '<p class="muted small">좌판을 불러오는 중…</p>');
    try {
      const data = await api('/api/admin/stalls?' + stallQuery(), { adminPin: state.adminPin });
      const items = data.items || [];
      const legacy = !data.counts;            // v1.0.9 서버: 숨김 API·사업자/검색 필터 없음
      const counts = data.counts || null;
      const narrowed = !!(state.stallUser || (state.stallQ || '').trim());
      const stLabel = state.stallStatus === 'hidden' ? ' · 숨김만' : (state.stallStatus === 'visible' ? ' · 노출중만' : '');

      const head = adminTabs('stalls') +
        (legacy
          ? '<div class="form-msg info">서버가 아직 v1.0.10 이전입니다. <b>🙈 숨김</b>과 <b>사업자 필터</b>는 서버 코드를 v1.0.10 으로 올린 뒤에 됩니다. 지금은 삭제·숨김 해제만 할 수 있습니다.</div>'
          : '') +
        '<div class="stall-tools">' +
          '<div class="stall-filters">' +
            stallFilterChip('all', '전체', counts ? counts.all : null) +
            stallFilterChip('visible', '노출중', counts ? counts.visible : null) +
            stallFilterChip('hidden', '숨김', counts ? counts.hidden : null) +
          '</div>' +
          '<label class="searchbox stall-search"><span aria-hidden="true">🔍</span>' +
            '<input id="stallQ" type="search" placeholder="제목 · 상점명 · 링크 검색" autocomplete="off" value="' + esc(state.stallQ || '') + '"></label>' +
        '</div>' +
        (state.stallUser
          ? '<div class="stall-userbar">🏪 <b>' + esc(state.stallUser.name || ('사업자 #' + state.stallUser.id)) + '</b> 사장님 좌판만 보는 중' +
              '<button class="stall-user-clear" id="stallUserClear" type="button">× 전체 보기</button></div>'
          : '') +
        '<p class="small muted" id="stallSummary" style="margin:0 0 10px">' +
          (narrowed ? '조건에 맞는 좌판 ' : (state.stallStatus === 'all' ? '전체 좌판 ' : '좌판 ')) + '<b style="color:var(--gold)">' + (data.total || 0) + '</b>개' +
          (stLabel ? ' <span class="muted">' + stLabel + '</span>' : '') +
        '</p>';

      const list = items.length
        ? items.map((s) => adminStallRow(s, legacy)).join('')
        : '<div class="form-msg info">' + (narrowed ? '조건에 맞는 좌판이 없습니다.' : '아직 등록된 좌판이 없습니다.') + '</div>';

      openModal('관리자 모드', head + '<div class="stall-list" id="stallList">' + list + '</div>', (root) => {
        bindAdminTabs(root);
        const input = root.querySelector('#stallQ');
        if (input) {
          let timer = null;
          input.addEventListener('input', () => {
            clearTimeout(timer);
            timer = setTimeout(() => { state.stallQ = input.value; renderAdminStalls(true); }, 320);
          });
          if (keepFocus) {
            input.focus();
            const n = input.value.length;
            try { input.setSelectionRange(n, n); } catch (e) { /* 구형 사파리 */ }
          }
        }
        root.querySelectorAll('[data-sfilter]').forEach((b) => {
          b.onclick = () => {
            if (state.stallStatus === b.dataset.sfilter) return;
            state.stallStatus = b.dataset.sfilter;
            renderAdminStalls();
          };
        });
        const clear = root.querySelector('#stallUserClear');
        if (clear) clear.onclick = () => { state.stallUser = null; renderAdminStalls(); };

        root.querySelectorAll('[data-stall-hide]').forEach((b) => {
          b.onclick = async () => {
            b.disabled = true;
            try {
              const res = await api('/api/admin/stalls/' + b.dataset.stallHide + '/hide', { method: 'POST', adminPin: state.adminPin });
              toast(res.message || '좌판을 숨겼습니다.', 'ok');
              await afterStallChange();
            } catch (e) { b.disabled = false; toast(e.message, 'err'); }
          };
        });
        root.querySelectorAll('[data-stall-restore]').forEach((b) => {
          b.onclick = async () => {
            b.disabled = true;
            try {
              await api('/api/admin/stalls/' + b.dataset.stallRestore + '/restore', { method: 'POST', adminPin: state.adminPin });
              toast('다시 노출했습니다.', 'ok');
              await afterStallChange();
            } catch (e) { b.disabled = false; toast(e.message, 'err'); }
          };
        });
        root.querySelectorAll('[data-stall-del]').forEach((b) => {
          b.onclick = async () => {
            const s = items.find((x) => String(x.id) === b.dataset.stallDel);
            const name = s && s.title ? s.title : '좌판 #' + b.dataset.stallDel;
            if (!confirm('“' + name + '” 을(를) 삭제할까요? 삭제하면 되돌릴 수 없습니다.')) return;
            b.disabled = true;
            try {
              await api('/api/admin/stalls/' + b.dataset.stallDel, { method: 'DELETE', adminPin: state.adminPin });
              toast('좌판을 삭제했습니다.', 'ok');
              await afterStallChange();
            } catch (e) { b.disabled = false; toast(e.message, 'err'); }
          };
        });
      });
    } catch (e) {
      openModal('관리자 모드', adminTabs('stalls') + '<div class="form-msg err">' + esc(e.message) + '</div>', bindAdminTabs);
    }
  }

  async function renderAdminNotices() {
    openModal('관리자 모드', '<p class="muted small">공지를 불러오는 중…</p>');
    try {
      const data = await api('/api/admin/notices', { adminPin: state.adminPin });
      const items = data.items || [];
      const editing = state.noticeEditingId
        ? items.find((n) => n.id === state.noticeEditingId)
        : null;
      if (state.noticeEditingId && !editing) state.noticeEditingId = null;
      const d = editing || { title: '', body: '', target: 'seller', active: true };

      const head = adminTabs('notices') +
        '<p class="small muted" style="margin:0 0 12px">공지 <b>' + items.length + '</b>건 · 노출 중 ' +
          '<b style="color:var(--green)">' + (data.active || 0) + '</b>건</p>';

      const form =
        '<div class="admin-notice-form">' +
          '<div class="field"><label for="nTitle">제목 <span class="counter"><span id="nTitleLen">0</span>/80</span></label>' +
          '<input id="nTitle" maxlength="80" placeholder="예) 12월 좌판장터 이벤트 안내" value="' + esc(d.title) + '"></div>' +
          '<div class="field"><label for="nBody">본문 <span class="counter"><span id="nBodyLen">0</span>/4000</span></label>' +
          '<textarea id="nBody" maxlength="4000" placeholder="사장님께 전할 내용을 적어 주세요. 여러 줄도 됩니다.">' + esc(d.body) + '</textarea></div>' +
          '<div class="field"><label for="nTarget">대상</label>' +
          '<select id="nTarget">' +
            '<option value="seller"' + (d.target === 'seller' ? ' selected' : '') + '>🔒 판매자 전용 (사업자 회원에게만)</option>' +
            '<option value="all"' + (d.target === 'all' ? ' selected' : '') + '>🌐 전체 공개 (비회원·개인 포함 모두)</option>' +
          '</select>' +
          '<div class="hint">판매자 전용 공지는 사업자 회원에게만 보이고, 손님·개인 회원에게는 절대 내려가지 않습니다.</div></div>' +
          '<label class="check"><input type="checkbox" id="nActive"' + (d.active ? ' checked' : '') + '> 바로 노출</label>' +
          '<div id="nMsg"></div>' +
          '<div style="display:flex;gap:8px;margin-top:11px">' +
            (editing ? '<button class="btn btn-ghost btn-block" id="nCancel" type="button">수정 취소</button>' : '') +
            '<button class="btn btn-primary btn-block" id="nSubmit" type="button">' + (editing ? '공지 수정 저장' : '공지 등록') + '</button>' +
          '</div>' +
        '</div>';

      const list = items.length ? items.map((n) => (
        '<div class="admin-notice' + (n.active ? '' : ' is-off') + '">' +
          '<div class="top">' +
            '<span class="n-target ' + (n.target === 'seller' ? 'seller' : 'all') + '">' + esc(n.target_label) + '</span>' +
            '<span class="small muted">#' + n.id + ' · ' + esc(fmtWhen(n.updated_at || n.created_at)) +
              (n.active ? '' : ' · 숨김') + '</span>' +
          '</div>' +
          '<div class="n-title">' + esc(n.title) + '</div>' +
          '<div class="n-body">' + nl2br(esc(n.body)) + '</div>' +
          '<div class="acts">' +
            '<button class="btn btn-ghost btn-sm" data-n-toggle="' + n.id + '" type="button">' + (n.active ? '숨김' : '노출') + '</button>' +
            '<button class="btn btn-ghost btn-sm" data-n-edit="' + n.id + '" type="button">수정</button>' +
            '<button class="btn btn-danger btn-sm" data-n-del="' + n.id + '" type="button">삭제</button>' +
          '</div>' +
        '</div>'
      )).join('') : '<p class="muted small">아직 등록한 공지가 없습니다. 위에서 첫 공지를 만들어 보세요.</p>';

      openModal('관리자 모드', head + form + '<p class="section-mini">등록된 공지</p>' + list, (root) => {
        bindAdminTabs(root);
        const titleEl = root.querySelector('#nTitle');
        const bodyEl = root.querySelector('#nBody');
        const titleLen = root.querySelector('#nTitleLen');
        const lenEl = root.querySelector('#nBodyLen');
        const msg = root.querySelector('#nMsg');
        const btn = root.querySelector('#nSubmit');
        const syncLen = () => {
          titleLen.textContent = titleEl.value.length;
          lenEl.textContent = bodyEl.value.length;
        };
        syncLen();
        titleEl.addEventListener('input', syncLen);
        bodyEl.addEventListener('input', syncLen);

        if (root.querySelector('#nCancel')) {
          root.querySelector('#nCancel').onclick = () => {
            state.noticeEditingId = null;
            renderAdminNotices();
          };
        }

        btn.onclick = async () => {
          const title = titleEl.value.trim();
          const text = bodyEl.value.trim();
          if (title.length < 2) {
            msg.innerHTML = '<div class="form-msg err">공지 제목을 2자 이상 적어 주세요.</div>';
            return;
          }
          if (text.length < 2) {
            msg.innerHTML = '<div class="form-msg err">공지 본문을 2자 이상 적어 주세요.</div>';
            return;
          }
          const payload = {
            title: title,
            body: text,
            target: root.querySelector('#nTarget').value,
            active: root.querySelector('#nActive').checked,
          };
          btn.disabled = true;
          btn.textContent = editing ? '저장 중…' : '등록 중…';
          try {
            if (editing) {
              await api('/api/admin/notices/' + editing.id, { method: 'PATCH', adminPin: state.adminPin, body: payload });
              state.noticeEditingId = null;
              toast('공지를 수정했습니다.', 'ok');
            } else {
              await api('/api/admin/notices', { method: 'POST', adminPin: state.adminPin, body: payload });
              toast(payload.active ? '공지를 등록했습니다.' : '공지를 숨김 상태로 저장했습니다.', 'ok');
            }
            await loadNotices({ auto: false });   // 관리자 공지 작업 직후에는 자동 팝업을 띄우지 않습니다.
            await renderAdminNotices();
          } catch (e) {
            msg.innerHTML = '<div class="form-msg err">' + esc(e.message) + '</div>';
            btn.disabled = false;
            btn.textContent = editing ? '공지 수정 저장' : '공지 등록';
          }
        };

        root.querySelectorAll('[data-n-toggle]').forEach((b) => {
          b.onclick = async () => {
            const n = items.find((x) => String(x.id) === b.dataset.nToggle);
            if (!n) return;
            try {
              await api('/api/admin/notices/' + n.id, { method: 'PATCH', adminPin: state.adminPin, body: { active: !n.active } });
              toast(n.active ? '공지를 숨겼습니다.' : '공지를 노출했습니다.', 'ok');
              await loadNotices({ auto: false });
              await renderAdminNotices();
            } catch (e) { toast(e.message, 'err'); }
          };
        });

        root.querySelectorAll('[data-n-edit]').forEach((b) => {
          b.onclick = () => {
            state.noticeEditingId = Number(b.dataset.nEdit);
            renderAdminNotices();
          };
        });

        root.querySelectorAll('[data-n-del]').forEach((b) => {
          b.onclick = async () => {
            const n = items.find((x) => String(x.id) === b.dataset.nDel);
            if (!n) return;
            if (!confirm('공지 “' + n.title + '” 을(를) 삭제할까요? 되돌릴 수 없습니다.')) return;
            try {
              await api('/api/admin/notices/' + n.id, { method: 'DELETE', adminPin: state.adminPin });
              if (state.noticeEditingId === n.id) state.noticeEditingId = null;
              toast('공지를 삭제했습니다.', 'ok');
              await loadNotices({ auto: false });
              await renderAdminNotices();
            } catch (e) { toast(e.message, 'err'); }
          };
        });
      });
    } catch (e) {
      openModal('관리자 모드', adminTabs('notices') + '<div class="form-msg err">' + esc(e.message) + '</div>', bindAdminTabs);
    }
  }

  // ── 관리자 · 입점 사업자 / 개별 쪽지 ───────────
  function sellerCard(s) {
    const phone = s.phone ? fmtPhone(s.phone) : '—';
    const search = [s.name, s.biz_no, s.phone].join(' ').toLowerCase();
    const newTag = s.unread_count > 0
      ? '<span class="msg-dot">새 쪽지 ' + s.unread_count + '</span>'
      : '';
    return (
      '<article class="seller-card" data-seller="' + s.id + '" data-search="' + esc(search) + '">' +
        '<div class="seller-top">' +
          '<div class="seller-name">' + esc(s.name) + ' ' + newTag + '</div>' +
          bizStatusBadge(s) +
        '</div>' +
        '<div class="seller-meta">' +
          '<span class="seller-k">휴대폰</span><span class="seller-v">' + esc(phone) + '</span>' +
          '<span class="seller-k">사업자번호</span><span class="seller-v">' + esc(fmtBizNo(s.biz_no)) + '</span>' +
          '<span class="seller-k">좌판</span><span class="seller-v">' + (s.stall_count || 0) + '개' +
            (s.hidden_count ? ' <span class="muted small">(숨김 ' + s.hidden_count + ')</span>' : '') + '</span>' +
          '<span class="seller-k">가입일</span><span class="seller-v">' + esc(String(s.created_at || '').slice(0, 10)) + '</span>' +
        '</div>' +
        '<div class="seller-acts">' +
          '<button class="btn btn-ghost btn-sm" type="button" data-stalls-of="' + s.id + '" data-stalls-name="' + esc(s.name) + '">🏪 좌판(' + (s.stall_count || 0) + ')</button>' +
          '<button class="btn btn-primary btn-sm" type="button" data-msg-to="' + s.id + '">✉️ 쪽지</button>' +
          (s.message_count ? '<span class="small muted">보낸 쪽지 ' + s.message_count + '통</span>' : '') +
        '</div>' +
      '</article>'
    );
  }

  function msgSentRow(m) {
    return (
      '<div class="msg-sent-item">' +
        '<div class="top">' +
          '<span class="small"><b>' + esc(m.shop || '(알 수 없음)') + '</b>' +
            (m.read_at
              ? '<span class="msg-read-tag">읽음 ' + esc(String(m.read_at).slice(5, 10)) + '</span>'
              : '<span class="msg-unread-tag">미읽음</span>') +
          '</span>' +
          '<span class="small muted">' + esc(fmtWhen(m.created_at)) + '</span>' +
        '</div>' +
        '<div class="msg-sent-title">' + esc(m.title) + '</div>' +
      '</div>'
    );
  }

  async function renderAdminSellers() {
    openModal('관리자 모드', '<p class="muted small">입점 사업자를 불러오는 중…</p>');
    try {
      const [data, sent] = await Promise.all([
        api('/api/admin/sellers', { adminPin: state.adminPin }),
        api('/api/admin/messages?limit=50', { adminPin: state.adminPin }),
      ]);
      const items = data.items || [];
      const msgs = sent.items || [];
      const head = adminTabs('sellers') +
        '<p class="small muted" style="margin:0 0 12px">입점 사업자 <b style="color:var(--gold)">' + items.length + '</b>곳 · ' +
          '보낸 쪽지 <b>' + (sent.total || 0) + '</b>통 (미읽음 <b style="color:var(--amber)">' + (sent.unread || 0) + '</b>) · ' +
          '<span id="sellerCount">' + items.length + '곳 표시</span></p>';
      const searchBox = items.length
        ? '<label class="searchbox seller-search"><span aria-hidden="true">🔍</span>' +
            '<input id="sellerQ" type="search" placeholder="상점명 · 사업자번호 · 휴대폰 검색" autocomplete="off" value="' + esc(state.sellerQ || '') + '"></label>'
        : '';
      const list = items.length
        ? items.map(sellerCard).join('')
        : '<div class="form-msg info">아직 가입한 사업자가 없습니다.</div>';
      const sentList = msgs.length
        ? msgs.map(msgSentRow).join('')
        : '<p class="muted small">아직 보낸 쪽지가 없습니다.</p>';

      openModal('관리자 모드',
        head + searchBox + '<div class="seller-list" id="sellerList">' + list + '</div>' +
        '<p class="section-mini" style="margin-top:16px">보낸 쪽지 · 읽음 상태</p>' +
        '<div class="msg-sent">' + sentList + '</div>',
        (root) => {
          bindAdminTabs(root);
          const input = root.querySelector('#sellerQ');
          const countEl = root.querySelector('#sellerCount');
          const applyFilter = () => {
            const k = (input.value || '').trim().toLowerCase();
            state.sellerQ = input.value;
            let shown = 0;
            root.querySelectorAll('[data-seller]').forEach((el) => {
              const hit = !k || (el.dataset.search || '').indexOf(k) !== -1;
              el.hidden = !hit;
              if (hit) shown += 1;
            });
            if (countEl) countEl.textContent = shown + '곳 표시';
          };
          if (input) {
            input.addEventListener('input', applyFilter);
            applyFilter();
          }
          root.querySelectorAll('[data-msg-to]').forEach((b) => {
            b.onclick = () => {
              const s = items.find((x) => String(x.id) === b.dataset.msgTo);
              if (s) openComposeMessage(s);
            };
          });
          // 🏪 좌판(N) → 좌판 관리 탭에서 그 사업자 좌판만 보기
          root.querySelectorAll('[data-stalls-of]').forEach((b) => {
            b.onclick = () => {
              const s = items.find((x) => String(x.id) === b.dataset.stallsOf);
              state.stallUser = {
                id: Number(b.dataset.stallsOf),
                name: (s && s.name) || b.dataset.stallsName || '',
              };
              state.stallStatus = 'all';
              state.stallQ = '';
              renderAdmin('stalls');
            };
          });
        }
      );
    } catch (e) {
      openModal('관리자 모드', adminTabs('sellers') + '<div class="form-msg err">' + esc(e.message) + '</div>', bindAdminTabs);
    }
  }

  function openComposeMessage(seller) {
    const body =
      '<div class="form-msg info"><b>' + esc(seller.name) + '</b> 사장님께만 보이는 쪽지입니다. ' +
        '사장님이 로그인하면 자동으로 뜨고, <b>확인</b>을 누르면 읽음으로 바뀝니다.</div>' +
      '<div class="field"><label for="msgTitle">제목 <span class="counter"><span id="msgTitleLen">0</span>/80</span></label>' +
        '<input id="msgTitle" maxlength="80" placeholder="예) 좌판 링크 수정 부탁드립니다"></div>' +
      '<div class="field"><label for="msgBody">본문 <span class="counter"><span id="msgBodyLen">0</span>/2000</span></label>' +
        '<textarea id="msgBody" maxlength="2000" placeholder="사장님께 전할 내용을 적어 주세요. 여러 줄도 됩니다."></textarea></div>' +
      '<div id="msgFormMsg"></div>' +
      '<div style="display:flex;gap:8px;margin-top:11px">' +
        '<button class="btn btn-ghost btn-block" id="msgCancel" type="button">취소</button>' +
        '<button class="btn btn-primary btn-block" id="msgSend" type="button">쪽지 보내기</button>' +
      '</div>';

    openModal('✉️ ' + seller.name + ' 님께 쪽지', body, (root) => {
      const t = root.querySelector('#msgTitle');
      const b = root.querySelector('#msgBody');
      const lenT = root.querySelector('#msgTitleLen');
      const lenB = root.querySelector('#msgBodyLen');
      const sync = () => { lenT.textContent = t.value.length; lenB.textContent = b.value.length; };
      t.addEventListener('input', sync);
      b.addEventListener('input', sync);
      root.querySelector('#msgCancel').onclick = () => renderAdminSellers();

      const send = root.querySelector('#msgSend');
      send.onclick = async () => {
        const title = t.value.trim();
        const text = b.value.trim();
        const box = root.querySelector('#msgFormMsg');
        if (title.length < 2) { box.innerHTML = '<div class="form-msg err">쪽지 제목을 2자 이상 적어 주세요.</div>'; return; }
        if (text.length < 2) { box.innerHTML = '<div class="form-msg err">쪽지 본문을 2자 이상 적어 주세요.</div>'; return; }
        send.disabled = true;
        send.textContent = '보내는 중…';
        try {
          await api('/api/admin/messages', {
            method: 'POST',
            adminPin: state.adminPin,
            body: { user_id: seller.id, title: title, body: text },
          });
          toast(seller.name + ' 님께 쪽지를 보냈습니다.', 'ok');
          await renderAdminSellers();
        } catch (e) {
          box.innerHTML = '<div class="form-msg err">' + esc(e.message) + '</div>';
          send.disabled = false;
          send.textContent = '쪽지 보내기';
        }
      };
    });
  }

  function reasonLabel(id) {
    const map = { scam: '사기·먹튀 의심', spam: '스팸·광고', illegal: '불법 링크', other: '기타' };
    return map[id] || id;
  }

  function openSafeLinks() {
    const platforms = (state.meta && state.meta.allowed_domains) || [];
    openModal('등록 가능한 링크 안내', (
      '<p class="small" style="margin-bottom:10px">좌판에는 <b>http/https 로 열리는 공개 스토어 링크</b>를 올릴 수 있습니다. ' +
      '스마트스토어·쿠팡 같은 주요 몰은 물론 <b>카페24·아임웹</b> 같은 쇼핑몰 호스팅과 <b>개인 자사몰 도메인</b>도 됩니다.</p>' +
      '<div class="domain-list">' + platforms.map((d) => '<span>' + esc(d) + '</span>').join('') + '</div>' +
      '<p class="muted small" style="margin-top:12px">주요 쇼핑몰과 그 서브주소, 그리고 자사몰 도메인을 모두 받습니다. ' +
      'localhost·사설 IP·내부망 주소, 단축 URL, 포트가 붙은 주소는 서버에서 자동으로 차단됩니다.</p>' +
      '<p class="muted small" style="margin-top:8px">신고가 ' +
        ((state.meta && state.meta.report_hide_threshold) || 3) +
        '건 쌓인 좌판은 자동으로 숨겨지고, 관리자가 확인합니다.</p>'
    ));
  }

  // ── 이벤트 연결 ──────────────────────────────
  function bind() {
    $('#loginBtn').onclick = () => openAuth('business', 'register');
    $('#heroJoinBtn').onclick = () => {
      if (state.user && state.user.kind === 'business') openStallForm(null);
      else openAuth('business', 'register');
    };
    $('#heroBrowseBtn').onclick = () => {
      $('#catRail').scrollIntoView({ behavior: 'smooth', block: 'start' });
    };
    $('#emptyJoinBtn').onclick = () => (state.user && state.user.kind === 'business' ? openStallForm(null) : openAuth('business', 'register'));
    $('#newStallBtn').onclick = () => openStallForm(null);
    $('#myAddBtn').onclick = () => openStallForm(null);
    $('#myStallsBtn').onclick = () => {
      $('#myArea').hidden = false;
      $('#myArea').scrollIntoView({ behavior: 'smooth', block: 'start' });
      loadMine();
    };
    $('#adminOpenBtn').onclick = openAdmin;
    $('#msgOpenBtn').onclick = () => {
      if (!state.user) { openAuth('business', 'login'); return; }
      loadMessages({ auto: false }).then(openMessages);
    };
    $('#safeLinkBtn').onclick = openSafeLinks;
    $('#noticeClose').onclick = hideNotice;
    $('#announceOpen').onclick = openNotices;
    $('#noticeOpenBtn').onclick = openNotices;
    $('#announceHide').onclick = () => {
      snoozeNoticesToday();
      renderAnnounce();
      toast('오늘 하루는 공지를 띄우지 않습니다. 상단 공지 버튼으로 다시 볼 수 있습니다.', 'info');
    };

    $('#logoutBtn').onclick = async () => {
      try { await api('/api/auth/logout', { method: 'POST' }); } catch (e) {}
      state.token = null; state.user = null;
      state.messages = []; state.msgUnread = 0; state.msgAutoShown = false;
      localStorage.removeItem(LS_TOKEN);
      renderAuthArea();
      $('#myArea').hidden = true;
      toast('로그아웃했습니다.', 'info');
      loadStalls();
      loadNotices();
    };

    let searchTimer = null;
    const input = $('#searchInput');
    input.addEventListener('input', () => {
      const v = input.value.trim();
      $('#searchClear').hidden = !v;
      clearTimeout(searchTimer);
      searchTimer = setTimeout(() => { state.q = v; loadStalls(); }, 320);
    });
    $('#searchClear').onclick = () => {
      input.value = '';
      $('#searchClear').hidden = true;
      state.q = '';
      loadStalls();
    };

    $$('.sort').forEach((b) => {
      b.onclick = () => {
        state.sort = b.dataset.sort;
        $$('.sort').forEach((x) => x.classList.toggle('is-on', x === b));
        loadStalls();
      };
    });
  }

  // ── 시작 ─────────────────────────────────────
  async function start() {
    bind();
    pingVisit();
    if (!API_BASE) {
      showNotice('API 주소가 설정되지 않았습니다. assets/config.js 의 <b>API_BASE</b> 를 확인해 주세요.', 'error');
    }
    await loadMeta();
    await loadMe();
    renderAuthArea();
    await loadMessages();   // 사업자 미읽음 쪽지 자동 팝업 (다른 모달을 덮지 않음)
    await Promise.all([loadStalls(), loadStats(), loadNotices()]);
    if (state.user && state.user.kind === 'business') await loadMine();
  }

  document.addEventListener('DOMContentLoaded', start);
})();
