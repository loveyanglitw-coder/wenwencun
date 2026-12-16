// 讓 App 可以加到主畫面、離線也能打開；每日資料與設定一律先抓最新的，沒網路時用上次存下來的
const CACHE = 'wwc-v4';
const SHELL = ['./', './index.html', './manifest.json', './edition.js', './firebase-config.js', './data/market.json', './data/listing.json', './icons/icon-192.png', './icons/icon-512.png'];
// Firebase 程式庫放在 gstatic，離線時也要能載入，才能讀到存在手機裡的帳本
const FB_V = '10.12.2';
const EXT = ['app', 'auth', 'firestore'].map(n => `https://www.gstatic.com/firebasejs/${FB_V}/firebase-${n}-compat.js`);
self.addEventListener('install', e => {
  e.waitUntil(caches.open(CACHE).then(c => Promise.all([
    ...SHELL.map(u => c.add(u).catch(() => {})),
    ...EXT.map(u => fetch(new Request(u, { mode: 'no-cors' })).then(r => c.put(u, r)).catch(() => {}))
  ])).then(() => self.skipWaiting()));
});
self.addEventListener('activate', e => { e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== CACHE).map(k => caches.delete(k)))).then(() => self.clients.claim())); });
const save = (req, r) => { if (r && (r.ok || r.type === 'opaque')) { const cp = r.clone(); caches.open(CACHE).then(c => c.put(req, cp)); } return r; };
self.addEventListener('fetch', e => {
  if (e.request.method !== 'GET') return;
  const url = new URL(e.request.url);
  // 外部的固定檔案（Firebase 程式庫、字型）：有存就直接用
  if (url.origin !== location.origin) {
    if (/^https:\/\/www\.gstatic\.com\/firebasejs\//.test(url.href) || /^https:\/\/fonts\.(googleapis|gstatic)\.com\//.test(url.href)) {
      e.respondWith(caches.match(e.request, { ignoreVary: true }).then(hit => hit || fetch(e.request).then(r => save(e.request, r))));
    }
    return;
  }
  const fresh = e.request.mode === 'navigate' || /\/$|index\.html|edition\.js|market\.json|listing\.json|firebase-config\.js/.test(url.pathname);
  if (fresh) {
    // 先抓最新的；訊號很差、網路卡住時最多等 4 秒，就改用上次存的，免得開 App 一直白畫面
    const cached = () => caches.match(e.request, { ignoreSearch: true }).then(hit => hit || (e.request.mode === 'navigate' ? caches.match('./index.html') : undefined));
    e.respondWith(new Promise(done => {
      let over = false;
      const net = fetch(e.request).then(r => save(e.request, r));
      const t = setTimeout(() => cached().then(hit => { if (hit && !over) { over = true; done(hit); } }), 4000);
      net.then(r => { clearTimeout(t); if (!over) { over = true; done(r); } }, () => { clearTimeout(t); cached().then(hit => { if (!over) { over = true; done(hit || Response.error()); } }); });
    }));
    return;
  }
  e.respondWith(caches.match(e.request).then(hit => {
    const net = fetch(e.request).then(r => save(e.request, r)).catch(() => hit);
    return hit || net;
  }));
});
