// The Record: what counts as valid, converting the old app's progress, and the Worker's
// compare-and-swap saves and daily backups, against an in-memory R2.

import { test } from "node:test";
import assert from "node:assert/strict";
import { handle } from "../src/index.js";
import { recordFromOldProgress, recordProblems } from "../../app/record.js";
import { FakeR2 } from "./fake-r2.js";

const ORIGIN = "https://rambam.shteig.ing";
const DAY = 24 * 60 * 60 * 1000;
const T0 = Date.UTC(2026, 11, 9, 12);

const record = (days = 2, settings = {}) => ({
  v: 1,
  n: 1022,
  settings: { start: "2026-10-12", effort: 788, wset: "hand", ...settings },
  days: Array.from({ length: days }, (_, i) => ({
    iso: new Date(Date.UTC(2026, 9, 12 + i)).toISOString().slice(0, 10),
    items: [[i, 1, 10]],
  })),
});

// ---- validation ---------------------------------------------------------------------------

test("a well-formed Record has no problems", () => {
  assert.deepEqual(recordProblems(record(41)), []);
  assert.deepEqual(recordProblems(record(0)), []);
});

test("malformed Records are described, not accepted", () => {
  const cases = [
    [null, /not an object/],
    [{ ...record(), v: 2 }, /v must be 1/],
    [{ ...record(), n: 0 }, /n must be/],
    [{ ...record(), extra: 1 }, /unknown field "extra"/],
    [record(1, { start: "2026-02-30" }), /settings.start/],
    [record(1, { effort: "788" }), /settings.effort/],
    [record(1, { effort: 10 }), /settings.effort/],
    [record(1, { wset: "Hand Weights!" }), /settings.wset/],
    [{ ...record(), days: [{ iso: "2026-10-13", items: [[0, 1, 2]] }, { iso: "2026-10-12", items: [[1, 1, 2]] }] }, /must come after/],
    [{ ...record(), days: [{ iso: "2026-10-12", items: [] }] }, /items must be a list/],
    [{ ...record(), days: [{ iso: "2026-10-12", items: [[1022, 1, 2]] }] }, /perekIndex/],
    [{ ...record(), days: [{ iso: "2026-10-12", items: [[0, 5, 2]] }] }, /perekIndex/],
    [{ ...record(), days: [{ iso: "2026-10-12", items: [[0, 1.5, 2]] }] }, /perekIndex/],
  ];
  for (const [r, pattern] of cases) {
    const problems = recordProblems(r);
    assert.ok(problems.some((p) => pattern.test(p)), `${JSON.stringify(r)?.slice(0, 80)} -> ${problems}`);
  }
});

test("the old app's progress (localStorage or gist) converts to a Record", () => {
  const old = { n: 1022, t: 1796689351368, days: record(41).days };
  const r = recordFromOldProgress(old, { effort: "788", wset: "hand" });
  assert.deepEqual(r.settings, { start: "2026-10-12", effort: 788, wset: "hand" });
  assert.equal(r.days.length, 41);
  assert.equal("t" in r, false, "device clocks are dropped");
  assert.deepEqual(recordProblems(r), []);
  assert.throws(() => recordFromOldProgress({ n: 1022 }, { effort: 788, wset: "hand" }), /Not progress/);
  assert.throws(() => recordFromOldProgress({ n: 1022, days: [{ iso: "x", items: [] }] }, { effort: 788, wset: "hand" }), /valid Record/);
});

// ---- the API ------------------------------------------------------------------------------

async function setup() {
  const env = {
    DATA: new FakeR2(),
    ASSETS: { fetch: async () => new Response("asset") },
    GITHUB_CLIENT_ID: "id",
    GITHUB_CLIENT_SECRET: "secret",
    DEV_SIGNIN: "1",
    ALLOWED_GITHUB_USERS: "",
  };
  let now = T0;
  const call = (path, { method = "GET", headers = {}, body, cookie, origin = "http://localhost:8787" } = {}) => {
    const h = new Headers({ "X-Requested-With": "XMLHttpRequest", ...headers });
    if (method !== "GET") h.set("Origin", origin);
    if (cookie) h.set("Cookie", cookie);
    return handle(new Request(origin + path, { method, headers: h, body }), env, { now: () => now });
  };
  // DEV_SIGNIN on localhost signs in as the test learner without GitHub.
  const signin = await handle(new Request("http://localhost:8787/api/v1/auth/github"), env, { now: () => now });
  const cookie = signin.headers.getSetCookie().find((c) => c.startsWith("rambam_session=")).split(";")[0];
  const as = (path, opts = {}) => call(path, { ...opts, cookie });
  const put = (r, headers) => as("/api/v1/record", { method: "PUT", headers, body: JSON.stringify(r) });
  return { env, as, put, call, setNow: (t) => { now = t; } };
}

test("a new learner has no Record; creating one needs If-None-Match: *", async () => {
  const t = await setup();
  assert.equal((await t.as("/api/v1/record")).status, 404);
  assert.equal((await t.put(record())).status, 428);
  const created = await t.put(record(), { "If-None-Match": "*" });
  assert.equal(created.status, 200);
  const { version } = await created.json();
  assert.ok(version);
  assert.equal(created.headers.get("ETag"), `"${version}"`);

  const again = await t.put(record(3), { "If-None-Match": "*" });
  assert.equal(again.status, 412, "can't create twice");
  const body = await again.json();
  assert.equal(body.version, version);
  assert.equal(body.record.days.length, 2);

  const me = await (await t.as("/api/v1/me")).json();
  assert.equal(me.hasRecord, true);
});

test("saving needs the current version; a stale save gets 412 with the current copy", async () => {
  const t = await setup();
  const v1 = (await (await t.put(record(1), { "If-None-Match": "*" })).json()).version;
  const v2 = (await (await t.put(record(2), { "If-Match": `"${v1}"` })).json()).version;
  assert.notEqual(v1, v2);

  const stale = await t.put(record(3), { "If-Match": `"${v1}"` });
  assert.equal(stale.status, 412);
  const body = await stale.json();
  assert.equal(body.version, v2);
  assert.equal(body.record.days.length, 2);

  const weak = await t.put(record(3), { "If-Match": `W/"${v2}"` });
  assert.equal(weak.status, 200, "weak ETags from Cloudflare's compression are accepted");
});

test("a version is a fingerprint of the content: re-saving identical content is not a conflict", async () => {
  const t = await setup();
  const v1 = (await (await t.put(record(2), { "If-None-Match": "*" })).json()).version;
  const same = await (await t.put(record(2), { "If-Match": v1 })).json();
  assert.equal(same.version, v1);
  assert.equal((await t.put(record(2), { "If-Match": v1 })).status, 200);
  assert.equal((await t.put(record(3), { "If-Match": v1 })).status, 200);
  assert.equal((await t.put(record(4), { "If-Match": v1 })).status, 412, "now really stale");
});

test("reading the Record gives its version, and 304 when nothing changed", async () => {
  const t = await setup();
  const { version } = await (await t.put(record(2), { "If-None-Match": "*" })).json();
  const res = await t.as("/api/v1/record");
  assert.equal(res.status, 200);
  assert.equal(res.headers.get("ETag"), `"${version}"`);
  const body = await res.json();
  assert.equal(body.version, version);
  assert.deepEqual(body.record, record(2));
  assert.equal((await t.as("/api/v1/record", { headers: { "If-None-Match": `"${version}"` } })).status, 304);
  assert.equal((await t.as("/api/v1/record", { headers: { "If-None-Match": '"older"' } })).status, 200);
});

test("invalid, oversized or non-JSON saves are refused and change nothing", async () => {
  const t = await setup();
  const bad = await t.put({ ...record(), v: 9 }, { "If-None-Match": "*" });
  assert.equal(bad.status, 400);
  assert.ok((await bad.json()).problems.length > 0);
  const notJson = await t.as("/api/v1/record", { method: "PUT", headers: { "If-None-Match": "*" }, body: "{oops" });
  assert.equal(notJson.status, 400);
  const huge = { ...record(), days: Array.from({ length: 4000 }, (_, i) => ({ iso: new Date(Date.UTC(2026, 0, 1) + i * DAY).toISOString().slice(0, 10), items: Array.from({ length: 10 }, () => [1, 1, 99]) })) };
  assert.equal((await t.put(huge, { "If-None-Match": "*" })).status, 413);
  assert.equal((await t.as("/api/v1/record")).status, 404);
});

test("each day's backup is that day's last save; backups list newest first and can be read", async () => {
  const t = await setup();
  let v = (await (await t.put(record(1), { "If-None-Match": "*" })).json()).version;
  v = (await (await t.put(record(2), { "If-Match": v })).json()).version;
  t.setNow(T0 + DAY);
  v = (await (await t.put(record(3), { "If-Match": v })).json()).version;
  t.setNow(T0 + 3 * DAY);
  v = (await (await t.put(record(3, { effort: 1000 }), { "If-Match": v })).json()).version;

  const { backups } = await (await t.as("/api/v1/backups")).json();
  assert.deepEqual(backups, [
    { date: "2026-12-12", completedDays: 3 },
    { date: "2026-12-10", completedDays: 3 },
    { date: "2026-12-09", completedDays: 2 },
  ]);
  const old = await (await t.as("/api/v1/backups/2026-12-09")).json();
  assert.equal(old.record.days.length, 2);
  assert.equal(old.record.settings.effort, 788);
  assert.equal((await t.as("/api/v1/backups/2026-12-11")).status, 404);

  // Restoring is a normal save of the backup's Record.
  const restored = await t.put(old.record, { "If-Match": v });
  assert.equal(restored.status, 200);
  assert.equal((await (await t.as("/api/v1/record")).json()).record.days.length, 2);
});

test("a learner can never see or change another learner's Record", async () => {
  const t = await setup();
  await t.put(record(5), { "If-None-Match": "*" });
  // A second learner, signed in through GitHub sign-in's storage directly.
  const { findOrCreateLearner } = await import("../src/learners.js");
  const { createSession } = await import("../src/auth/sessions.js");
  const other = await findOrCreateLearner(t.env.DATA, { id: 999, login: "other" }, T0);
  const cookie = (await createSession(t.env.DATA, other.learnerId, T0)).split(";")[0];
  assert.equal((await t.call("/api/v1/record", { cookie })).status, 404);
  assert.deepEqual((await (await t.call("/api/v1/backups", { cookie })).json()).backups, []);
  const theirs = await t.call("/api/v1/record", { method: "PUT", cookie, headers: { "If-None-Match": "*" }, body: JSON.stringify(record(1)) });
  assert.equal(theirs.status, 200);
  assert.equal((await (await t.as("/api/v1/record")).json()).record.days.length, 5, "first learner unaffected");
});

test("record calls need a sign-in", async () => {
  const t = await setup();
  assert.equal((await t.call("/api/v1/record")).status, 401);
  assert.equal((await t.call("/api/v1/backups")).status, 401);
});
