/* Service worker for the Rambam Yad schedule PWA.
 *
 * Offline first. The app itself (pages, app/*.js, manifest, icons) is precached on install and
 * always served from that copy, so the app opens at once with or without a signal. CACHE carries
 * a hash of those files, filled in by scripts/build-site.mjs, so every deploy that changes them
 * changes this file: the browser then installs the new version behind the open app, and the page
 * reloads into it (see the end of the schedule page). Paths are relative.
 */
const CACHE = 'rambam-yad-f8349707e431';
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
  /* the English Steinsaltz notes, the Raavad's English and the diagrams are still being filled in: ask
   * the network first, so new English shows the first time a halakha is opened. The stored copy is for
   * when there is no signal or it takes over 4 seconds; a late answer is still stored for next time. */
  if (/\/(texts_(st_en|rv)\/[^/]+\.json|diagrams\/[^/]+)$/.test(url.pathname)) {
    const fresh = fetch(req, { cache: 'no-cache' }).then(res =>
      res.ok ? caches.open(TEXT_CACHE).then(cache => cache.put(req, res.clone())).then(() => res) : res);
    e.waitUntil(fresh.catch(() => {}));
    e.respondWith(
      caches.open(TEXT_CACHE).then(cache => cache.match(req, { ignoreSearch: true })).then(hit => {
        if (!hit) return fresh;
        const slow = new Promise(r => setTimeout(() => r(hit), 4000));
        return Promise.race([fresh.then(res => res.ok ? res : hit, () => hit), slow]);
      })
    );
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
