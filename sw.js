/* Service worker for the Rambam Yad schedule PWA.
 *
 * Offline first. The app itself (pages, app/*.js, manifest, icons) is precached on install and
 * always served from that copy, so the app opens at once with or without a signal. CACHE carries
 * a hash of those files, filled in by scripts/build-site.mjs, so every deploy that changes them
 * changes this file: the browser then installs the new version behind the open app, and the page
 * reloads into it (see the end of the schedule page). Paths are relative.
 */
const CACHE = 'rambam-yad-@@BUILD@@';
/* The Hebrew text (texts/*.json, ~12 MB), the English translation (texts_en/*.json, ~17 MB), the
 * English Steinsaltz notes, the Raavad (texts_rv/*.json) and Steinsaltz's Hebrew glosses fetched from Sefaria live in their own
 * cache: each file is stored on first use (the page downloads them all in the background), the texts are read
 * cache-first, and a new deploy never throws it away. */
const TEXT_CACHE = 'rambam-texts-v1';
const PRECACHE = [
  './',
  './index.html',
  './output/rambam_schedule.html',
  './manifest.webmanifest',
  './app/account.js',
  './app/api.js',
  './app/device.js',
  './app/record.js',
  './app/sync.js',
  './icons/icon-192.png',
  './icons/icon-512.png',
  './icons/icon-maskable-512.png',
  './icons/apple-touch-icon.png',
];

/* With a signal that is there but useless, a fetch can hang for a minute: give up sooner. */
function fetchWithin(req, ms, init) {
  return Promise.race([fetch(req, init), new Promise((_, rej) => setTimeout(() => rej(new Error('timeout')), ms))]);
}

self.addEventListener('install', e => {
  e.waitUntil(caches.open(CACHE)
    .then(c => c.addAll(PRECACHE.map(u => new Request(u, { cache: 'reload' }))))
    .then(() => self.skipWaiting()));
});

self.addEventListener('activate', e => {
  e.waitUntil(
    caches.keys()
      .then(keys => Promise.all(keys.filter(k => k !== CACHE && k !== TEXT_CACHE).map(k => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

function store(cache, req, res) {
  if (res && res.ok) cache.put(req, res.clone());
  return res;
}

/* The English Steinsaltz notes, the Raavad and the diagrams change as the translations are filled in.
 * SUMS (filled in by scripts/build-site.mjs) is a short hash of each, so a stored copy that is still
 * right is never downloaded again and a changed one is fetched once. */
const SUMS = {/*@@SUMS@@*/};
const checked = new Set();
function sumKey(u) { return new URL(u).pathname.split('/').slice(-2).join('/'); }
async function isCurrent(key, res) {
  if (!SUMS[key] || checked.has(key)) return true;
  const d = new Uint8Array(await crypto.subtle.digest('SHA-256', await res.clone().arrayBuffer()));
  const ok = Array.from(d.slice(0, 5), b => b.toString(16).padStart(2, '0')).join('') === SUMS[key];
  if (ok) checked.add(key);
  return ok;
}
async function current(cache, req) {
  const hit = await cache.match(req, { ignoreSearch: true });
  if (hit && await isCurrent(sumKey(req.url), hit)) return hit;
  try {
    const res = await fetchWithin(req, hit ? 8000 : 20000, { cache: 'no-cache' });
    if (res.ok) await cache.put(req, res.clone());
    return res.ok || !hit ? res : hit;
  } catch (err) {
    if (hit) return hit;
    throw err;
  }
}
/* the page asks for this after opening: bring stored copies that have changed up to date for offline use */
self.addEventListener('message', e => {
  if (e.data === 'switch') { self.skipWaiting(); return; }   // a new version left waiting by an earlier visit
  if (e.data !== 'refresh') return;
  e.waitUntil(caches.open(TEXT_CACHE).then(async cache => {
    for (const req of await cache.keys()) if (!self.registration.installing && !self.registration.waiting && SUMS[sumKey(req.url)]) await current(cache, req).catch(() => {});
  }));
});

self.addEventListener('fetch', e => {
  const req = e.request;
  const url = new URL(req.url);
  /* Steinsaltz's word notes come from Sefaria's API: cache-first, so re-reading works offline */
  const steinsaltz = req.method === 'GET' && url.origin === 'https://www.sefaria.org' &&
    url.pathname.startsWith('/api/texts/Steinsaltz');
  if (req.method !== 'GET' || (url.origin !== self.location.origin && !steinsaltz)) return;
  /* sign-in and syncing always go straight to the network: a cached copy would swallow the
   * sign-in redirects */
  if (url.origin === self.location.origin && url.pathname.startsWith('/api/')) return;
  /* still being filled in: the stored copy, unless this version of the app has a newer one */
  if (/\/(texts_(st_en|rv)\/[^/]+\.json|diagrams\/[^/]+)$/.test(url.pathname)) {
    e.respondWith(caches.open(TEXT_CACHE).then(cache => current(cache, req)));
    return;
  }
  if (steinsaltz || /\/texts(_en)?\/[^/]+\.json$/.test(url.pathname)) {
    e.respondWith(
      caches.open(TEXT_CACHE).then(cache =>
        cache.match(req, { ignoreSearch: true })
          .then(hit => hit || fetchWithin(req, 20000).then(res => store(cache, req, res))))
    );
    return;
  }
  /* the app itself: the copy that came with this version; a page this version doesn't know falls
   * back to the network, then to the front page */
  e.respondWith(
    caches.open(CACHE).then(cache =>
      cache.match(req, { ignoreSearch: true }).then(hit => {
        if (hit) return hit;
        return fetchWithin(req, 10000)
          .then(res => store(cache, req, res))
          .catch(() => req.mode === 'navigate' ? cache.match('./index.html') : Response.error());
      }))
  );
});
