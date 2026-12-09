/* Rambam Yad moved to https://rambam.shteig.ing. This replaces the old app's service worker: it
 * deletes the old app's caches (only those named rambam-*, since other sites share this origin),
 * unregisters itself and reloads open pages, which then come from the network: the "moved" page. */
self.addEventListener('install', function () { self.skipWaiting(); });
self.addEventListener('activate', function (e) {
  e.waitUntil(
    caches.keys()
      .then(function (ks) { return Promise.all(ks.filter(function (k) { return /^rambam-/.test(k); }).map(function (k) { return caches.delete(k); })); })
      .then(function () { return self.registration.unregister(); })
      .then(function () { return self.clients.matchAll({ type: 'window' }); })
      .then(function (cs) { cs.forEach(function (c) { c.navigate(c.url); }); })
  );
});
