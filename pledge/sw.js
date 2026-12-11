// 質押維持率試算：加到主畫面後離線也能打開（程式、Firebase 連線程式、字型、收盤價都存一份在手機）
const CACHE = 'pledge-v2';
const SHELL = ['./', './index.html', './manifest.json', './icons/icon-180.png', './icons/icon-192.png', './icons/icon-512.png', '../firebase-config.js', '../data/market.json'];
const FBV = 'https://www.gstatic.com/firebasejs/10.12.2/';
const SDK = ['firebase-app-compat.js', 'firebase-auth-compat.js', 'firebase-firestore-compat.js'].map(f => FBV + f);
self.addEventListener('install', e => { e.waitUntil(caches.open(CACHE).then(async c => {
  await c.addAll(SHELL.slice(0, 6));
  await Promise.all(SHELL.slice(6).concat(SDK).map(u => c.add(u).catch(() => {})));   // 這些抓不到也不影響安裝
}).then(() => self.skipWaiting())); });
self.addEventListener('activate', e => { e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k.startsWith('pledge-') && k !== CACHE).map(k => caches.delete(k)))).then(() => self.clients.claim())); });
const put = (req, r) => { if (r && (r.ok || r.type === 'opaque')) { const cp = r.clone(); caches.open(CACHE).then(c => c.put(req, cp)); } return r; };
self.addEventListener('fetch', e => {
  const req = e.request, url = new URL(req.url);
  if (req.method !== 'GET') return;
  if (url.origin !== location.origin) {
    // Firebase 連線程式（固定版本）與 Google 字型：手機有存就用存的，沒有再上網抓
    if (url.href.startsWith(FBV) || /fonts\.(googleapis|gstatic)\.com$/.test(url.hostname))
      e.respondWith(caches.match(req).then(hit => hit || fetch(req).then(r => put(req, r))));
    return;
  }
  const fresh = req.mode === 'navigate' || /\/$|index\.html|market\.json|firebase-config\.js/.test(url.pathname);
  if (fresh) { e.respondWith(fetch(req.mode === 'navigate' ? req.url : req, { cache: 'no-cache' }).then(r => put(req, r)).catch(() => caches.match(req, { ignoreSearch: true }).then(h => h || caches.match('./index.html')))); return; }
  e.respondWith(caches.match(req).then(hit => { const net = fetch(req).then(r => put(req, r)).catch(() => hit); return hit || net; }));
});
