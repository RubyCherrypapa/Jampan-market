/* 좌판장터 — 설치형 앱(PWA) 껍데기 캐시 (v1.0.10)
   · 화면 파일은 네트워크 우선(배포가 바로 반영), 네트워크가 끊겼을 때만 캐시로 엽니다.
   · API(/market-api/) 와 다른 도메인 요청은 절대 가로채지 않고 그대로 통과시킵니다.
   · 캐시에는 정적 자산만 담습니다. */
const CACHE = 'jampan-shell-v1.0.10';

const OFFLINE = new URL('./index.html', self.location.href).href;

const SHELL = [
  './',
  './index.html',
  './assets/style.css',
  './assets/app.js',
  './assets/config.js',
  './assets/icon.svg',
  './manifest.json',
  './icons/icon-192.png',
  './icons/icon-512.png',
  './icons/icon-maskable-512.png',
  './icons/apple-touch-icon.png'
];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches
      .open(CACHE)
      .then((cache) =>
        // 한 파일이 빠져도 설치는 되게: 파일별로 담고 실패는 넘깁니다.
        Promise.allSettled(SHELL.map((url) => cache.add(new Request(url, { cache: 'reload' }))))
      )
      .then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (event) => {
  const req = event.request;

  // GET 만 다룹니다(POST 등 API 쓰기는 그대로 통과).
  if (req.method !== 'GET') return;

  let url;
  try {
    url = new URL(req.url);
  } catch (e) {
    return;
  }

  // 다른 도메인(API 서버, 스토어 링크)은 손대지 않습니다.
  if (url.origin !== self.location.origin) return;

  // 같은 도메인에 /market-api/ 가 붙은 경우에도 절대 캐시하지 않습니다.
  if (url.pathname.indexOf('/market-api/') !== -1) return;

  // 범위 요청은 브라우저에 맡깁니다.
  if (req.headers.has('range')) return;

  // 화면 이동: 네트워크 우선 → 끊기면 캐시한 첫 화면
  if (req.mode === 'navigate') {
    event.respondWith(
      fetch(req)
        .then((res) => {
          putCopy(req, res);
          return res;
        })
        .catch(() =>
          caches
            .match(req)
            .then((hit) => hit || caches.match(OFFLINE))
            .then((hit) => hit || caches.match(new URL('./', self.location.href).href))
        )
    );
    return;
  }

  // 정적 자산: 네트워크 우선 → 끊기면 캐시
  event.respondWith(
    fetch(req)
      .then((res) => {
        putCopy(req, res);
        return res;
      })
      .catch(() => caches.match(req).then((hit) => hit || Response.error()))
  );
});

function putCopy(req, res) {
  if (!res || !res.ok || res.type !== 'basic') return;
  const copy = res.clone();
  caches.open(CACHE).then((cache) => cache.put(req, copy)).catch(() => {});
}
