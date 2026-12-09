// The page's sync (app/sync.js) against the real Worker and an in-memory R2: devices are
// separate storages and cookie jars talking to the same Worker, so these test the whole path.

import { test } from "node:test";
import assert from "node:assert/strict";
import { handle } from "../src/index.js";
import { createSession } from "../src/auth/sessions.js";
import { findOrCreateLearner } from "../src/learners.js";
import { createApi } from "../../app/api.js";
import { createSync, LOST_MESSAGE } from "../../app/sync.js";
import { KEYS } from "../../app/device.js";
import { FakeR2 } from "./fake-r2.js";

const HOST = "http://localhost:8787";
const N = 1022;
const DEFAULTS = { start: "2026-10-12", effort: 788, wset: "hand" };
const FIRST = { start: "2026-12-10", effort: 788, wset: "hand" };

// A deterministic schedule: day i covers perek i. Ticking "through day k" keeps days 0..k-1.
const DAY = (i) => ({ iso: new Date(Date.UTC(2026, 9, 12 + i)).toISOString().slice(0, 10), items: [[i, 1, 10]] });
const days = (k) => Array.from({ length: k }, (_, i) => DAY(i));
const rec = (k, settings = {}) => ({ v: 1, n: N, settings: { ...DEFAULTS, ...settings }, days: days(k) });

class MemoryStorage {
  constructor() { this.map = new Map(); }
  getItem(k) { return this.map.has(k) ? this.map.get(k) : null; }
  setItem(k, v) { this.map.set(k, String(v)); }
  removeItem(k) { this.map.delete(k); }
}

function server() {
  return {
    DATA: new FakeR2(),
    ASSETS: { fetch: async () => new Response("asset") },
    GITHUB_CLIENT_ID: "id",
    GITHUB_CLIENT_SECRET: "secret",
    DEV_SIGNIN: "1",
    ALLOWED_GITHUB_USERS: "",
    clock: Date.UTC(2026, 11, 9, 12),
  };
}

/** One device: its own storage and cookie jar. */
function device(env, { asks = {} } = {}) {
  const jar = new Map();
  let online = true;
  const fetchImpl = async (url, init = {}) => {
    if (!online) throw new TypeError("Failed to fetch");
    const headers = new Headers(init.headers);
    if (init.method && init.method !== "GET") headers.set("Origin", HOST);
    if (jar.size) headers.set("Cookie", [...jar].map(([k, v]) => `${k}=${v}`).join("; "));
    const req = new Request(HOST + url, { method: init.method ?? "GET", headers, body: init.body });
    const res = await handle(req, env, { now: () => env.clock });
    for (const c of res.headers.getSetCookie()) {
      const [pair] = c.split(";");
      const [k, v] = pair.split("=");
      if (/Max-Age=0/.test(c) || !v) jar.delete(k); else jar.set(k, v);
    }
    return res;
  };
  const storage = new MemoryStorage();
  const seen = { shown: [], statuses: [], notices: [], asked: [] };
  const timers = [];
  const d = {
    storage,
    seen,
    setOnline: (v) => { online = v; },
    /** Signs this device in as a GitHub user (the dev user by default), like the OAuth callback. */
    async signIn(github = { id: 0, login: "dev" }) {
      const learner = await findOrCreateLearner(env.DATA, github, env.clock);
      const cookie = await createSession(env.DATA, learner.learnerId, env.clock);
      const [k, v] = cookie.split(";")[0].split("=");
      jar.set(k, v);
      return learner;
    },
    signOutServerSide: () => jar.clear(),
    open() {
      d.sync = createSync({
        api: createApi(fetchImpl),
        storage,
        n: N,
        defaults: DEFAULTS,
        firstSettings: () => FIRST,
        show: (r) => seen.shown.push(r),
        status: (s) => seen.statuses.push(s),
        ask: {
          moveGuest: async (k) => { seen.asked.push(["moveGuest", k]); return asks.moveGuest ?? true; },
          discardOther: async (login) => { seen.asked.push(["discardOther", login]); return asks.discardOther ?? true; },
          notify: (t) => seen.notices.push(t),
        },
        setTimer: (f) => { timers.push(f); return timers.length; },
        clearTimer: () => {},
      });
      return d.sync.start();
    },
    status: () => d.sync.status(),
    shownNow: () => d.sync.current(),
    /** Runs the debounced sync the page would run two seconds after a change. */
    async flush() {
      while (timers.length) await timers.shift()();
    },
  };
  return d;
}

const savedRecord = async (env, learnerId) => {
  const obj = await env.DATA.get(`learners/${learnerId}/record.json`);
  return obj ? obj.json() : null;
};

// ---- guests --------------------------------------------------------------------------------

test("a guest's ticks stay on the device, in the keys the app has always used", async () => {
  const env = server();
  const a = device(env);
  a.storage.setItem(KEYS.guestProgress, JSON.stringify({ n: N, days: days(3) }));
  a.storage.setItem(KEYS.guestPrefs, JSON.stringify({ effort: "750", start: "2026-10-12", wset: "hand" }));
  const shown = a.open();
  assert.deepEqual(shown, rec(3, { effort: 750 }), "existing guest data opens as the schedule");
  await a.sync.refresh();
  assert.equal(a.status().kind, "guest");

  a.sync.changed(rec(4, { effort: 750 }));
  assert.deepEqual(JSON.parse(a.storage.getItem(KEYS.guestProgress)), { n: N, days: days(4) });
  assert.equal(JSON.parse(a.storage.getItem(KEYS.guestPrefs)).effort, "750");
  assert.equal(env.DATA.keys("learners/").length, 0, "nothing reaches the server");
});

test("a guest with no data opens on the page's defaults", () => {
  const a = device(server());
  assert.deepEqual(a.open(), rec(0));
});

// ---- first sign-in -------------------------------------------------------------------------

test("first sign-in with no Record: the guest's days move in when the learner agrees", async () => {
  const env = server();
  const a = device(env);
  a.storage.setItem(KEYS.guestProgress, JSON.stringify({ n: N, days: days(5) }));
  a.storage.setItem(KEYS.guestPrefs, JSON.stringify({ effort: "750", start: "2026-10-12", wset: "hand" }));
  const learner = await a.signIn();
  a.open();
  await a.sync.refresh();
  assert.deepEqual(a.seen.asked, [["moveGuest", 5]]);
  assert.equal(a.status().kind, "synced");
  assert.equal(a.status().login, "dev");
  assert.deepEqual(await savedRecord(env, learner.learnerId), rec(5, { effort: 750 }));
});

test("first sign-in with no Record: declining starts from the first-settings rule", async () => {
  const env = server();
  const a = device(env, { asks: { moveGuest: false } });
  a.storage.setItem(KEYS.guestProgress, JSON.stringify({ n: N, days: days(5) }));
  const learner = await a.signIn();
  a.open();
  await a.sync.refresh();
  assert.deepEqual(await savedRecord(env, learner.learnerId), { v: 1, n: N, settings: FIRST, days: [] });
  assert.deepEqual(a.shownNow(), { v: 1, n: N, settings: FIRST, days: [] });
  assert.ok(a.storage.getItem(KEYS.guestProgress), "the guest's data stays on the device");
});

test("first sign-in when the Record exists: the Record wins and the guest data is left alone", async () => {
  const env = server();
  const a = device(env);
  await a.signIn();
  a.open();
  await a.sync.refresh();
  a.sync.changed(rec(8));
  await a.flush();

  const b = device(env);
  b.storage.setItem(KEYS.guestProgress, JSON.stringify({ n: N, days: days(2) }));
  await b.signIn();
  b.open();
  await b.sync.refresh();
  assert.deepEqual(b.seen.asked, [], "no question: the Record decides");
  assert.deepEqual(b.shownNow(), rec(8));
  assert.deepEqual(JSON.parse(b.storage.getItem(KEYS.guestProgress)).days, days(2));
});

// ---- two devices ---------------------------------------------------------------------------

async function twoDevices(startDays = 2) {
  const env = server();
  const a = device(env), b = device(env);
  const learner = await a.signIn();
  await b.signIn();
  a.open();
  await a.sync.refresh();
  a.sync.changed(rec(startDays));
  await a.flush();
  b.open();
  await b.sync.refresh();
  assert.deepEqual(b.shownNow(), rec(startDays));
  return { env, a, b, learner };
}

test("a device that changed nothing takes the Record as it is now", async () => {
  const { a, b } = await twoDevices();
  a.sync.changed(rec(3));
  await a.flush();
  await b.sync.refresh();
  assert.deepEqual(b.shownNow(), rec(3));
  assert.equal(b.status().kind, "synced");
  await b.sync.refresh();                      // nothing new: a 304, and nothing shown again
  assert.equal(b.seen.shown.filter((r) => r.days.length === 3).length, 1);
});

test("both devices only ticked forward: the longer run is kept, nothing is lost", async () => {
  const { env, a, b, learner } = await twoDevices(2);
  a.sync.changed(rec(3));
  await a.flush();
  b.sync.changed(rec(5));                      // B hadn't seen A's tick
  await b.flush();
  assert.deepEqual(await savedRecord(env, learner.learnerId), rec(5));
  assert.deepEqual(b.seen.notices, []);
  // and the other way round: the shorter run arriving second doesn't shorten the Record
  a.sync.changed(rec(4));
  await a.flush();
  assert.deepEqual(await savedRecord(env, learner.learnerId), rec(5));
  assert.deepEqual(a.shownNow(), rec(5));
  assert.deepEqual(a.seen.notices, []);
});

test("an untick on one device beats a tick on another, and the loser is told", async () => {
  const { env, a, b, learner } = await twoDevices(4);
  a.sync.changed(rec(1));                      // A unticks back to day 1
  await a.flush();
  b.sync.changed(rec(6));                      // B, not knowing, ticks forward
  await b.flush();
  assert.deepEqual(await savedRecord(env, learner.learnerId), rec(1));
  assert.deepEqual(b.shownNow(), rec(1));
  assert.deepEqual(b.seen.notices, [LOST_MESSAGE]);
});

test("schedule settings changed on one device and days ticked on another: the Record wins", async () => {
  const { env, a, b, learner } = await twoDevices(2);
  a.sync.changed(rec(2, { effort: 900 }));
  await a.flush();
  b.sync.changed(rec(3));
  await b.flush();
  assert.deepEqual(await savedRecord(env, learner.learnerId), rec(2, { effort: 900 }));
  assert.deepEqual(b.seen.notices, [LOST_MESSAGE]);
});

// ---- offline and lapsed sign-ins -----------------------------------------------------------

test("offline changes wait on the device and go out once it's back", async () => {
  const { env, b, learner } = await twoDevices(2);
  b.setOnline(false);
  b.sync.changed(rec(3));
  await b.flush();
  assert.equal(b.status().kind, "offline");
  assert.equal(b.status().pending, true);

  // the app is closed and reopened, still offline: the change is still there
  b.open();
  assert.deepEqual(b.shownNow(), rec(3));

  b.setOnline(true);
  await b.sync.refresh();
  assert.equal(b.status().kind, "synced");
  assert.equal(b.status().pending, false);
  assert.deepEqual(await savedRecord(env, learner.learnerId), rec(3));
});

test("a sign-in that ended keeps the changes until the same learner signs in again", async () => {
  const { env, b, learner } = await twoDevices(2);
  b.signOutServerSide();
  b.sync.changed(rec(3));
  await b.flush();
  assert.equal(b.status().kind, "signed-out");
  assert.equal(b.status().pending, true);
  assert.deepEqual(await savedRecord(env, learner.learnerId), rec(2));

  await b.signIn();
  await b.sync.refresh();
  assert.deepEqual(await savedRecord(env, learner.learnerId), rec(3));
});

test("someone else signing in on the device: the first learner's unsaved changes are discarded", async () => {
  const { env, b, learner } = await twoDevices(2);
  b.signOutServerSide();
  b.sync.changed(rec(3));
  await b.flush();

  const other = await b.signIn({ id: 77, login: "someone" });
  await b.sync.refresh();
  assert.deepEqual(b.seen.asked.at(-1), ["discardOther", "dev"]);
  assert.equal(b.status().login, "someone");
  assert.deepEqual(await savedRecord(env, learner.learnerId), rec(2), "never sent into either Record");
  assert.deepEqual((await savedRecord(env, other.learnerId)).days, []);
});

test("declining to discard signs the newcomer out and keeps the changes", async () => {
  const env = server();
  const b = device(env, { asks: { discardOther: false } });
  await b.signIn();
  b.open();
  await b.sync.refresh();
  b.signOutServerSide();
  b.sync.changed(rec(3));
  await b.flush();
  await b.signIn({ id: 77, login: "someone" });
  await b.sync.refresh();
  assert.equal(b.status().kind, "signed-out");
  assert.equal(b.status().login, "dev");
  assert.equal(b.status().pending, true);
});

// ---- the rest ------------------------------------------------------------------------------

test("signing out takes the learner's data off the device and goes back to the guest's", async () => {
  const { b } = await twoDevices(3);
  b.storage.setItem(KEYS.guestProgress, JSON.stringify({ n: N, days: days(1) }));
  await b.sync.signOut();
  assert.equal(b.status().kind, "guest");
  assert.equal(b.storage.getItem(KEYS.learner), null);
  assert.deepEqual(b.shownNow().days, days(1));
  await b.sync.refresh();
  assert.equal(b.status().kind, "guest", "the server sign-in ended too");
});

test("a Record from a newer app is never shown or overwritten", async () => {
  const { env, b, learner } = await twoDevices(2);
  const newer = { ...rec(2), v: 2, extra: "from the future" };
  await env.DATA.put(`learners/${learner.learnerId}/record.json`, JSON.stringify(newer));
  b.sync.changed(rec(3));
  await b.flush();
  assert.equal(b.status().kind, "needs-update");
  assert.deepEqual(await savedRecord(env, learner.learnerId), newer);
  assert.ok(!b.seen.shown.some((r) => r.v === 2));

  const c = device(env);
  await c.signIn();
  c.open();
  await c.sync.refresh();
  assert.equal(c.status().kind, "needs-update");
  assert.ok(!c.seen.shown.some((r) => r.v === 2));
  assert.equal(c.open().v, 1, "reopening shows an empty schedule, not the newer Record");
});

test("restoring yesterday's backup brings back days and settings together, and saves at once", async () => {
  const { env, b, learner } = await twoDevices(4);
  env.clock += 24 * 60 * 60 * 1000;
  b.sync.changed(rec(0, { effort: 900 }));     // the next day: "Forget all", and a new pace
  await b.flush();
  const backups = await b.sync.backups();
  assert.deepEqual(backups.map((x) => [x.date, x.completedDays]), [["2026-12-10", 0], ["2026-12-09", 4]]);
  const restored = await b.sync.backup("2026-12-09");
  await b.sync.replace(restored);
  assert.deepEqual(await savedRecord(env, learner.learnerId), rec(4));
  assert.deepEqual(b.shownNow(), rec(4));
});

test("a Record deleted on the server is saved again from the device", async () => {
  const { env, b, learner } = await twoDevices(3);
  await env.DATA.delete(`learners/${learner.learnerId}/record.json`);
  await b.sync.refresh();
  assert.deepEqual(await savedRecord(env, learner.learnerId), rec(3));
});
