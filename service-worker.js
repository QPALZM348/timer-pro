const CACHE_NAME = 'timer-pro-v3.3.1-20261216b';
// 动态获取基础路径（兼容根路径和子路径部署）
const BASE = self.registration.scope.replace(/\/$/, '');
const ASSETS = [
  BASE + '/',
  BASE + '/index.html',
  BASE + '/main.js',
  BASE + '/manifest.json',
  BASE + '/supabase.min.js',
  BASE + '/icon-192.png',
  BASE + '/icon-512.png'
];

// 安装：预缓存核心资源
self.addEventListener('install', (e) => {
  e.waitUntil(
    caches.open(CACHE_NAME)
      .then((cache) => cache.addAll(ASSETS))
      .then(() => self.skipWaiting())
  );
});

// 激活：清理旧缓存
self.addEventListener('activate', (e) => {
  e.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(
        keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k))
      ))
      .then(() => self.clients.claim())
  );
});

// 请求：
//  - 页面(HTML) 走「网络优先」——保证每次更新后打开就是最新版
//  - 图标/JS/音乐等静态资源仍走「缓存优先」——省流量、断网可用
self.addEventListener('fetch', (e) => {
  if (e.request.method !== 'GET') return;

  const accept = e.request.headers.get('accept') || '';
  const isHTML = e.request.mode === 'navigate' || accept.indexOf('text/html') >= 0;

  if (isHTML) {
    e.respondWith(
      fetch(e.request, { cache: 'no-store' })
        .then((response) => {
          if (response && response.status === 200 && response.type === 'basic') {
            const clone = response.clone();
            caches.open(CACHE_NAME).then((cache) => cache.put(e.request, clone)).catch(() => {});
          }
          return response;
        })
        .catch(() => {
          return caches.match(e.request).then((r) => r || caches.match(BASE + '/index.html'));
        })
    );
    return;
  }

  e.respondWith(
    caches.match(e.request)
      .then((cached) => {
        if (cached) return cached;
        return fetch(e.request).then((response) => {
          if (response && response.status === 200 && response.type === 'basic') {
            const clone = response.clone();
            caches.open(CACHE_NAME).then((cache) => cache.put(e.request, clone)).catch(() => {});
          }
          return response;
        }).catch(() => cached);
      })
  );
});