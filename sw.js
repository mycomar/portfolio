/* Keeps the app itself on the phone so it opens without a connection.
   The portfolio data is never stored here: phone.js keeps its encrypted copy. */
const CACHE = 'portfolio-20261227111726';
const CORE = ["./", "style.css?v=20261227111726", "phone.css?v=20261227111726", "phone.js?v=20261227111726", "news.js?v=20261227111726", "look.js?v=20261227111726", "app.js?v=20261227111726", "manifest.webmanifest", "funds.json", "apple-touch-icon.png", "icon-192.png", "icon-512.png", "https://cdn.jsdelivr.net/npm/chart.js@4.4.1/dist/chart.umd.min.js"];

self.addEventListener('install', e => {
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(CORE)).then(() => self.skipWaiting()));
});
self.addEventListener('activate', e => {
  e.waitUntil(caches.keys()
    .then(keys => Promise.all(keys.filter(k => k.startsWith('portfolio-') && k !== CACHE).map(k => caches.delete(k))))
    .then(() => self.clients.claim()));
});
self.addEventListener('fetch', e => {
  const req = e.request, url = new URL(req.url);
  if (req.method !== 'GET' || url.pathname.endsWith('.bin')) return;
  if (req.mode === 'navigate') {      // newest page when online, the saved one when offline or slow
    const net = fetch(req).then(r => { if (r.ok) { const copy = r.clone(); caches.open(CACHE).then(c => c.put('./', copy)); } return r; });
    const slow = new Promise(r => setTimeout(r, 4000, null));
    e.respondWith(Promise.race([net.catch(() => null), slow]).then(r => r || caches.match('./')).then(r => r || net));
    return;
  }
  if (url.origin === location.origin || url.hostname === 'cdn.jsdelivr.net') e.respondWith(caches.match(req).then(r => r || fetch(req)));
});
