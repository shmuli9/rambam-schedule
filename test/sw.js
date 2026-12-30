/* Service worker for the Rambam Yad schedule PWA.
 *
 * Offline first. The app itself (pages, app/*.js, manifest, icons) is precached on install and
 * always served from that copy, so the app opens at once with or without a signal. CACHE carries
 * a hash of those files, filled in by scripts/build-site.mjs, so every deploy that changes them
 * changes this file: the browser then installs the new version behind the open app, and the page
 * reloads into it (see the end of the schedule page). Paths are relative.
 */
const CACHE = 'rambam-yad-7f2a09c137f9';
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
const SUMS = {'texts_st_en/Mishneh_Torah_Admission_into_the_Sanctuary.json':'2404dff46b','texts_st_en/Mishneh_Torah_Agents_and_Partners.json':'061abd7503','texts_st_en/Mishneh_Torah_Appraisals_and_Devoted_Property.json':'d0b98e6115','texts_st_en/Mishneh_Torah_Blessings.json':'3425c46784','texts_st_en/Mishneh_Torah_Borrowing_and_Deposit.json':'33397c7b70','texts_st_en/Mishneh_Torah_Circumcision.json':'dd4742c06b','texts_st_en/Mishneh_Torah_Creditor_and_Debtor.json':'905fa01160','texts_st_en/Mishneh_Torah_Daily_Offerings_and_Additional_Offerings.json':'ba14d4e35f','texts_st_en/Mishneh_Torah_Damages_to_Property.json':'ae8def24d1','texts_st_en/Mishneh_Torah_Defilement_by_a_Corpse.json':'bd48466cfa','texts_st_en/Mishneh_Torah_Defilement_by_Leprosy.json':'b617653e6b','texts_st_en/Mishneh_Torah_Defilement_of_Foods.json':'cd26fee118','texts_st_en/Mishneh_Torah_Diverse_Species.json':'f69acdc62c','texts_st_en/Mishneh_Torah_Divorce.json':'c6ae721484','texts_st_en/Mishneh_Torah_Eruvin.json':'3e11a6f81e','texts_st_en/Mishneh_Torah_Fasts.json':'b92eef727f','texts_st_en/Mishneh_Torah_Festival_Offering.json':'89f90aab65','texts_st_en/Mishneh_Torah_Firstlings.json':'213f6b04bc','texts_st_en/Mishneh_Torah_First_Fruits_and_other_Gifts_to_Priests_Outside_the_Sanctuary.json':'ea00e2532a','texts_st_en/Mishneh_Torah_Forbidden_Foods.json':'3fb048dfe9','texts_st_en/Mishneh_Torah_Forbidden_Intercourse.json':'e514244dfd','texts_st_en/Mishneh_Torah_Foreign_Worship_and_Customs_of_the_Nations.json':'9f24a5a92d','texts_st_en/Mishneh_Torah_Foundations_of_the_Torah.json':'c6339604ce','texts_st_en/Mishneh_Torah_Fringes.json':'93a587849f','texts_st_en/Mishneh_Torah_Gifts_to_the_Poor.json':'9877dac12c','texts_st_en/Mishneh_Torah_Heave_Offerings.json':'f7f06e41dd','texts_st_en/Mishneh_Torah_Hiring.json':'19bfec0b9a','texts_st_en/Mishneh_Torah_Human_Dispositions.json':'d8d7a22217','texts_st_en/Mishneh_Torah_Immersion_Pools.json':'e1f10d75da','texts_st_en/Mishneh_Torah_Inheritances.json':'fc3efe78d8','texts_st_en/Mishneh_Torah_Kings_and_Wars.json':'6b2bb56d69','texts_st_en/Mishneh_Torah_Leavened_and_Unleavened_Bread.json':'6f7a311a44','texts_st_en/Mishneh_Torah_Levirate_Marriage_and_Release.json':'883bf39f6f','texts_st_en/Mishneh_Torah_Marriage.json':'b4ce7c3d1e','texts_st_en/Mishneh_Torah_Mourning.json':'e3214ab810','texts_st_en/Mishneh_Torah_Murderer_and_the_Preservation_of_Life.json':'25c34f4cd2','texts_st_en/Mishneh_Torah_Nazariteship.json':'e630688eaf','texts_st_en/Mishneh_Torah_Neighbors.json':'6a5a0e6fe5','texts_st_en/Mishneh_Torah_Oaths.json':'e8c52ee852','texts_st_en/Mishneh_Torah_Offerings_for_Those_with_Incomplete_Atonement.json':'4763d8bc5e','texts_st_en/Mishneh_Torah_Offerings_for_Unintentional_Transgressions.json':'47cf5e291a','texts_st_en/Mishneh_Torah_One_Who_Injures_a_Person_or_Property.json':'dd8a85d1f6','texts_st_en/Mishneh_Torah_Other_Sources_of_Defilement.json':'cc9a974ce2','texts_st_en/Mishneh_Torah_Ownerless_Property_and_Gifts.json':'db6fb9fac8','texts_st_en/Mishneh_Torah_Paschal_Offering.json':'15d2d7f2e6','texts_st_en/Mishneh_Torah_Plaintiff_and_Defendant.json':'a3ca7508e9','texts_st_en/Mishneh_Torah_Prayer_and_the_Priestly_Blessing.json':'850ef5059d','texts_st_en/Mishneh_Torah_Reading_the_Shema.json':'82473c9c1a','texts_st_en/Mishneh_Torah_Rebels.json':'5d0a63e2c8','texts_st_en/Mishneh_Torah_Red_Heifer.json':'7dd0e51c65','texts_st_en/Mishneh_Torah_Repentance.json':'73c6f0b56d','texts_st_en/Mishneh_Torah_Rest_on_a_Holiday.json':'0cda47129f','texts_st_en/Mishneh_Torah_Rest_on_the_Tenth_of_Tishrei.json':'9d47c9b3f8','texts_st_en/Mishneh_Torah_Ritual_Slaughter.json':'5648bcdd2a','texts_st_en/Mishneh_Torah_Robbery_and_Lost_Property.json':'f21f364982','texts_st_en/Mishneh_Torah_Sabbath.json':'fc807b5a85','texts_st_en/Mishneh_Torah_Sabbatical_Year_and_the_Jubilee.json':'6afd8884ec','texts_st_en/Mishneh_Torah_Sacrifices_Rendered_Unfit.json':'00b1560aee','texts_st_en/Mishneh_Torah_Sacrificial_Procedure.json':'7388c595d7','texts_st_en/Mishneh_Torah_Sales.json':'3f58e6db4c','texts_st_en/Mishneh_Torah_Sanctification_of_the_New_Month.json':'e3fab5c320','texts_st_en/Mishneh_Torah_Scroll_of_Esther_and_Hanukkah.json':'efb339c0c1','texts_st_en/Mishneh_Torah_Second_Tithes_and_Fourth_Year_s_Fruit.json':'d213cad0e6','texts_st_en/Mishneh_Torah_Service_on_the_Day_of_Atonement.json':'826d1c3ac8','texts_st_en/Mishneh_Torah_Sheqel_Dues.json':'f51a89c5f9','texts_st_en/Mishneh_Torah_Shofar_Sukkah_and_Lulav.json':'1a39ffb3bf','texts_st_en/Mishneh_Torah_Slaves.json':'d83ad2793b','texts_st_en/Mishneh_Torah_Substitution.json':'5c52f876f1','texts_st_en/Mishneh_Torah_Tefillin_Mezuzah_and_the_Torah_Scroll.json':'58faf1ba8a','texts_st_en/Mishneh_Torah_Testimony.json':'6c80772d83','texts_st_en/Mishneh_Torah_Theft.json':'c9974dd59f','texts_st_en/Mishneh_Torah_The_Chosen_Temple.json':'4fcf5387ae','texts_st_en/Mishneh_Torah_The_Order_of_Prayer.json':'0702ce526e','texts_st_en/Mishneh_Torah_The_Sanhedrin_and_the_Penalties_within_Their_Jurisdiction.json':'bf358ab26d','texts_st_en/Mishneh_Torah_Things_Forbidden_on_the_Altar.json':'088eb206b3','texts_st_en/Mishneh_Torah_Those_Who_Defile_Bed_or_Seat.json':'f2965b9b56','texts_st_en/Mishneh_Torah_Tithes.json':'0b39562262','texts_st_en/Mishneh_Torah_Torah_Study.json':'631dc15c7c','texts_st_en/Mishneh_Torah_Trespass.json':'c51b2264ac','texts_st_en/Mishneh_Torah_Vessels.json':'7ab7cc8e65','texts_st_en/Mishneh_Torah_Vessels_of_the_Sanctuary_and_Those_Who_Serve_Therein.json':'1a5af62b65','texts_st_en/Mishneh_Torah_Virgin_Maiden.json':'b3cf674ee9','texts_st_en/Mishneh_Torah_Vows.json':'078b6e3614','texts_st_en/Mishneh_Torah_Woman_Suspected_of_Infidelity.json':'faa09e9fca','texts_rv/Mishneh_Torah_Admission_into_the_Sanctuary.json':'1648df35c1','texts_rv/Mishneh_Torah_Agents_and_Partners.json':'b34a9512a5','texts_rv/Mishneh_Torah_Appraisals_and_Devoted_Property.json':'b013ba87e1','texts_rv/Mishneh_Torah_Blessings.json':'9dc6054f97','texts_rv/Mishneh_Torah_Borrowing_and_Deposit.json':'1e8a106888','texts_rv/Mishneh_Torah_Circumcision.json':'9d2a5e4e07','texts_rv/Mishneh_Torah_Creditor_and_Debtor.json':'4d80aed67a','texts_rv/Mishneh_Torah_Daily_Offerings_and_Additional_Offerings.json':'6b0e42134e','texts_rv/Mishneh_Torah_Damages_to_Property.json':'6259197faf','texts_rv/Mishneh_Torah_Defilement_by_a_Corpse.json':'c337eddcb9','texts_rv/Mishneh_Torah_Defilement_by_Leprosy.json':'edec840ebd','texts_rv/Mishneh_Torah_Defilement_of_Foods.json':'ec8df69e46','texts_rv/Mishneh_Torah_Diverse_Species.json':'2f70374147','texts_rv/Mishneh_Torah_Divorce.json':'35bccfda69','texts_rv/Mishneh_Torah_Eruvin.json':'e7ba066d33','texts_rv/Mishneh_Torah_Fasts.json':'eed5cae1d7','texts_rv/Mishneh_Torah_Festival_Offering.json':'694966d8df','texts_rv/Mishneh_Torah_Firstlings.json':'bc712701a7','texts_rv/Mishneh_Torah_First_Fruits_and_other_Gifts_to_Priests_Outside_the_Sanctuary.json':'8cea80e7a6','texts_rv/Mishneh_Torah_Forbidden_Foods.json':'5f3431c88c','texts_rv/Mishneh_Torah_Forbidden_Intercourse.json':'adacaa81ef','texts_rv/Mishneh_Torah_Foreign_Worship_and_Customs_of_the_Nations.json':'0b6b8e3551','texts_rv/Mishneh_Torah_Foundations_of_the_Torah.json':'7c47a6d4b7','texts_rv/Mishneh_Torah_Fringes.json':'e1571e397c','texts_rv/Mishneh_Torah_Gifts_to_the_Poor.json':'8af39e9c98','texts_rv/Mishneh_Torah_Heave_Offerings.json':'e55abf2177','texts_rv/Mishneh_Torah_Hiring.json':'90fd98cdb2','texts_rv/Mishneh_Torah_Human_Dispositions.json':'4b49f824f5','texts_rv/Mishneh_Torah_Immersion_Pools.json':'53f8f320a5','texts_rv/Mishneh_Torah_Inheritances.json':'526a6035f7','texts_rv/Mishneh_Torah_Kings_and_Wars.json':'843a05f55a','texts_rv/Mishneh_Torah_Leavened_and_Unleavened_Bread.json':'d2164bdac2','texts_rv/Mishneh_Torah_Levirate_Marriage_and_Release.json':'87cafc898f','texts_rv/Mishneh_Torah_Marriage.json':'1999f3b27c','texts_rv/Mishneh_Torah_Mourning.json':'d608fb5a6b','texts_rv/Mishneh_Torah_Murderer_and_the_Preservation_of_Life.json':'6e86db4d6d','texts_rv/Mishneh_Torah_Nazariteship.json':'7923ac664c','texts_rv/Mishneh_Torah_Neighbors.json':'9defe412cc','texts_rv/Mishneh_Torah_Oaths.json':'3acac87e37','texts_rv/Mishneh_Torah_Offerings_for_Those_with_Incomplete_Atonement.json':'52db3d5407','texts_rv/Mishneh_Torah_Offerings_for_Unintentional_Transgressions.json':'86e51cb0d7','texts_rv/Mishneh_Torah_One_Who_Injures_a_Person_or_Property.json':'06bb226f10','texts_rv/Mishneh_Torah_Other_Sources_of_Defilement.json':'5d785c8d81','texts_rv/Mishneh_Torah_Ownerless_Property_and_Gifts.json':'ce88f0325e','texts_rv/Mishneh_Torah_Paschal_Offering.json':'2941f03224','texts_rv/Mishneh_Torah_Plaintiff_and_Defendant.json':'e1cfe1c075','texts_rv/Mishneh_Torah_Prayer_and_the_Priestly_Blessing.json':'bb89d2e1e9','texts_rv/Mishneh_Torah_Reading_the_Shema.json':'57cb3c9e28','texts_rv/Mishneh_Torah_Rebels.json':'1f17d8d75a','texts_rv/Mishneh_Torah_Red_Heifer.json':'5dae5b81c0','texts_rv/Mishneh_Torah_Repentance.json':'ee2d20d4f6','texts_rv/Mishneh_Torah_Rest_on_a_Holiday.json':'d371a16511','texts_rv/Mishneh_Torah_Rest_on_the_Tenth_of_Tishrei.json':'c07b6d7ca9','texts_rv/Mishneh_Torah_Ritual_Slaughter.json':'8657d034b5','texts_rv/Mishneh_Torah_Robbery_and_Lost_Property.json':'2fb34d1f51','texts_rv/Mishneh_Torah_Sabbath.json':'4af8c6d44b','texts_rv/Mishneh_Torah_Sabbatical_Year_and_the_Jubilee.json':'2b121b5afb','texts_rv/Mishneh_Torah_Sacrifices_Rendered_Unfit.json':'0d22348e51','texts_rv/Mishneh_Torah_Sacrificial_Procedure.json':'5c5e4588f3','texts_rv/Mishneh_Torah_Sales.json':'a475342fad','texts_rv/Mishneh_Torah_Sanctification_of_the_New_Month.json':'989c353b2c','texts_rv/Mishneh_Torah_Scroll_of_Esther_and_Hanukkah.json':'5b00165e3d','texts_rv/Mishneh_Torah_Second_Tithes_and_Fourth_Year_s_Fruit.json':'14981af637','texts_rv/Mishneh_Torah_Service_on_the_Day_of_Atonement.json':'44e81b449a','texts_rv/Mishneh_Torah_Sheqel_Dues.json':'3943c0d36e','texts_rv/Mishneh_Torah_Shofar_Sukkah_and_Lulav.json':'55223d8861','texts_rv/Mishneh_Torah_Slaves.json':'a00a12d128','texts_rv/Mishneh_Torah_Substitution.json':'0e1d444724','texts_rv/Mishneh_Torah_Tefillin_Mezuzah_and_the_Torah_Scroll.json':'60947fa0b4','texts_rv/Mishneh_Torah_Testimony.json':'6328f6841b','texts_rv/Mishneh_Torah_Theft.json':'d5101cfde4','texts_rv/Mishneh_Torah_The_Chosen_Temple.json':'8102d735be','texts_rv/Mishneh_Torah_The_Sanhedrin_and_the_Penalties_within_Their_Jurisdiction.json':'2392e17fec','texts_rv/Mishneh_Torah_Things_Forbidden_on_the_Altar.json':'1e47a44c2e','texts_rv/Mishneh_Torah_Those_Who_Defile_Bed_or_Seat.json':'29420321cc','texts_rv/Mishneh_Torah_Tithes.json':'b8d9d3d2e5','texts_rv/Mishneh_Torah_Torah_Study.json':'8f299add63','texts_rv/Mishneh_Torah_Trespass.json':'0f6ab900be','texts_rv/Mishneh_Torah_Vessels.json':'63b699e70d','texts_rv/Mishneh_Torah_Vessels_of_the_Sanctuary_and_Those_Who_Serve_Therein.json':'2dbd2159b1','texts_rv/Mishneh_Torah_Virgin_Maiden.json':'a8a9266310','texts_rv/Mishneh_Torah_Vows.json':'4d34c5c98a','texts_rv/Mishneh_Torah_Woman_Suspected_of_Infidelity.json':'a95d833ec5','diagrams/index.json':'ad318a13b5','diagrams/kh-chalakim.svg':'7d724636f5','diagrams/kh-dechiyot-days.svg':'f94f1427d5','diagrams/kh-machzor.svg':'46da6ab0a4','diagrams/kh-molad-example.svg':'b92fd1ec6b','diagrams/kh-months.svg':'89018947d6','diagrams/kh-noon-rule.svg':'54c771e4b2','diagrams/kh-year-lengths.svg':'c27f57a8d3','diagrams/kh-year-types.svg':'e79f666ad1','diagrams/sukkah-size.svg':'cdd39e457a','diagrams/tefillin-order.svg':'83dded8c6d','diagrams/tefillin-square.svg':'9a4395c62b','diagrams/yt-angels.svg':'c6614e8ef9','diagrams/yt-elements-cycle.svg':'52b4ee2372','diagrams/yt-elements.svg':'a6f059b5d0','diagrams/yt-mazalot.svg':'381ed8de08','diagrams/yt-sizes.svg':'22b8a39b7e','diagrams/yt-spheres.svg':'b541c5dfd8','diagrams/yt-three-kinds.svg':'2dd4dd16a0'};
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
