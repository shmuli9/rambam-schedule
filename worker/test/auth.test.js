// Sign in with GitHub, device sign-ins, and the API's request checks, run against an in-memory
// R2 and a fake GitHub. No network, no wrangler.

import { test } from "node:test";
import assert from "node:assert/strict";
import { handle } from "../src/index.js";
import { MAX_IDLE_MS, REFRESH_MS } from "../src/auth/sessions.js";
import { FakeR2 } from "./fake-r2.js";

const ORIGIN = "https://rambam.shteig.ing";
const T0 = Date.UTC(2026, 11, 9);

function setup({ vars = {}, github = { id: 101, login: "shmuli9" } } = {}) {
  const env = {
    DATA: new FakeR2(),
    ASSETS: { fetch: async () => new Response("asset") },
    GITHUB_CLIENT_ID: "client-id",
    GITHUB_CLIENT_SECRET: "client-secret",
    DEV_SIGNIN: "0",
    ALLOWED_GITHUB_USERS: "",
    ...vars,
  };
  const calls = [];
  const gh = { user: github, tokenOk: true };
  const fakeFetch = async (url, init = {}) => {
    calls.push({ url: String(url), init });
    if (String(url) === "https://github.com/login/oauth/access_token") {
      return gh.tokenOk
        ? Response.json({ access_token: "gho_test", token_type: "bearer" })
        : Response.json({ error: "bad_verification_code" });
    }
    if (String(url) === "https://api.github.com/user") return Response.json(gh.user);
    throw new Error(`unexpected fetch ${url}`);
  };
  let now = T0;
  const clock = { set: (t) => { now = t; } };
  const call = (path, { method = "GET", headers = {}, cookie, origin = ORIGIN } = {}) => {
    const h = new Headers(headers);
    if (cookie) h.set("Cookie", cookie);
    return handle(new Request(origin + path, { method, headers: h, redirect: "manual" }), env, {
      fetch: fakeFetch,
      now: () => now,
    });
  };
  const page = (path, opts = {}) =>
    call(path, {
      ...opts,
      headers: { "X-Requested-With": "XMLHttpRequest", ...(opts.method === "POST" ? { Origin: ORIGIN } : {}), ...opts.headers },
    });
  return { env, calls, gh, clock, call, page };
}

/** Name=value pairs from a response's Set-Cookie headers. */
function cookiesOf(res) {
  const out = {};
  for (const c of res.headers.getSetCookie()) {
    const [pair] = c.split(";");
    const i = pair.indexOf("=");
    out[pair.slice(0, i)] = pair.slice(i + 1);
  }
  return out;
}

/** Runs the whole sign-in and returns the session cookie ("rambam_session=..."). */
async function signIn(t, next = "/output/rambam_schedule.html") {
  const start = await t.call(`/api/v1/auth/github?next=${encodeURIComponent(next)}`);
  const state = new URL(start.headers.get("Location")).searchParams.get("state");
  const oauth = cookiesOf(start).rambam_oauth;
  const back = await t.call(`/api/v1/auth/github/callback?code=abc&state=${state}`, { cookie: `rambam_oauth=${oauth}` });
  assert.equal(back.status, 302, await back.clone().text());
  return { res: back, cookie: `rambam_session=${cookiesOf(back).rambam_session}` };
}

test("starting sign-in sends the browser to GitHub with no scopes and remembers state", async () => {
  const t = setup();
  const res = await t.call("/api/v1/auth/github?next=/output/rambam_schedule.html");
  assert.equal(res.status, 302);
  const to = new URL(res.headers.get("Location"));
  assert.equal(to.origin + to.pathname, "https://github.com/login/oauth/authorize");
  assert.equal(to.searchParams.get("client_id"), "client-id");
  assert.equal(to.searchParams.get("redirect_uri"), `${ORIGIN}/api/v1/auth/github/callback`);
  assert.equal(to.searchParams.get("scope"), null);
  assert.ok(to.searchParams.get("state").length >= 20);
  const set = res.headers.getSetCookie().find((c) => c.startsWith("rambam_oauth="));
  assert.match(set, /Path=\/api\/v1\/auth\/github; Max-Age=600; HttpOnly; Secure; SameSite=Lax/);
});

test("a full sign-in creates the learner, sets a year-long device cookie and returns to the page", async () => {
  const t = setup();
  const { res, cookie } = await signIn(t, "/output/rambam_schedule.html");
  assert.equal(res.headers.get("Location"), "/output/rambam_schedule.html");
  const set = res.headers.getSetCookie().find((c) => c.startsWith("rambam_session="));
  assert.match(set, /Path=\/api; Max-Age=34560000; HttpOnly; Secure; SameSite=Lax/);
  assert.equal(t.env.DATA.keys("index/github/").length, 1);

  const me = await t.page("/api/v1/me", { cookie });
  assert.equal(me.status, 200);
  const body = await me.json();
  assert.equal(body.login, "shmuli9");
  assert.equal(body.hasRecord, false);
  assert.equal(me.headers.get("Cache-Control"), "no-store");

  // The GitHub token was used for the user lookup and is stored nowhere.
  assert.ok(t.calls.some((c) => c.init.headers?.Authorization === "Bearer gho_test"));
  for (const key of t.env.DATA.keys()) assert.ok(!(await (await t.env.DATA.get(key)).text()).includes("gho_test"));
});

test("signing in again, on another device, finds the same learner", async () => {
  const t = setup();
  const a = await signIn(t);
  const b = await signIn(t);
  assert.notEqual(a.cookie, b.cookie);
  const idA = (await (await t.page("/api/v1/me", { cookie: a.cookie })).json()).learnerId;
  const idB = (await (await t.page("/api/v1/me", { cookie: b.cookie })).json()).learnerId;
  assert.equal(idA, idB);
  assert.equal(t.env.DATA.keys(`learners/${idA}/sessions/`).length, 2);
});

test("different GitHub accounts get different learners", async () => {
  const t = setup();
  const a = await signIn(t);
  t.gh.user = { id: 202, login: "someone-else" };
  const b = await signIn(t);
  const idA = (await (await t.page("/api/v1/me", { cookie: a.cookie })).json()).learnerId;
  const idB = (await (await t.page("/api/v1/me", { cookie: b.cookie })).json()).learnerId;
  assert.notEqual(idA, idB);
});

test("the callback refuses a missing or mismatched state", async () => {
  const t = setup();
  const start = await t.call("/api/v1/auth/github");
  const oauth = cookiesOf(start).rambam_oauth;
  const noCookie = await t.call("/api/v1/auth/github/callback?code=abc&state=x");
  assert.equal(noCookie.status, 400);
  const wrong = await t.call("/api/v1/auth/github/callback?code=abc&state=wrong", { cookie: `rambam_oauth=${oauth}` });
  assert.equal(wrong.status, 400);
  assert.equal(t.calls.length, 0, "GitHub is never contacted");
  assert.equal(t.env.DATA.keys().length, 0);
});

test("a cancelled or failed GitHub sign-in creates nothing", async () => {
  const t = setup();
  const start = await t.call("/api/v1/auth/github");
  const state = new URL(start.headers.get("Location")).searchParams.get("state");
  const cookie = `rambam_oauth=${cookiesOf(start).rambam_oauth}`;
  const denied = await t.call(`/api/v1/auth/github/callback?error=access_denied&state=${state}`, { cookie });
  assert.equal(denied.status, 400);
  t.gh.tokenOk = false;
  const failed = await t.call(`/api/v1/auth/github/callback?code=abc&state=${state}`, { cookie });
  assert.equal(failed.status, 502);
  assert.equal(t.env.DATA.keys().length, 0);
});

test("next can only point back into this site", async () => {
  for (const next of ["//evil.example/x", "https://evil.example/", "/\\evil.example", "javascript:alert(1)", "/ok\r\nX: y"]) {
    const t = setup();
    const { res } = await signIn(t, next);
    assert.equal(res.headers.get("Location"), "/", next);
  }
});

test("page calls need X-Requested-With, POSTs need a same-origin Origin, and a sign-in", async () => {
  const t = setup();
  const { cookie } = await signIn(t);
  assert.equal((await t.call("/api/v1/me", { cookie })).status, 400);
  assert.equal((await t.page("/api/v1/me")).status, 401);
  const crossSite = await t.call("/api/v1/signout", {
    method: "POST",
    cookie,
    headers: { "X-Requested-With": "XMLHttpRequest", Origin: "https://evil.example" },
  });
  assert.equal(crossSite.status, 403);
  assert.equal((await t.page("/api/v1/me", { cookie })).status, 200, "still signed in");
  assert.equal((await t.page("/api/v1/me", { cookie: "rambam_session=not.a.valid.cookie" })).status, 401);
});

test("signing out ends this device only; signing out others ends the rest", async () => {
  const t = setup();
  const phone = await signIn(t);
  const laptop = await signIn(t);
  const tablet = await signIn(t);

  const out = await t.page("/api/v1/signout", { method: "POST", cookie: tablet.cookie });
  assert.equal(out.status, 204);
  assert.equal(cookiesOf(out).rambam_session, "");
  assert.equal((await t.page("/api/v1/me", { cookie: tablet.cookie })).status, 401);
  assert.equal((await t.page("/api/v1/me", { cookie: phone.cookie })).status, 200);

  const others = await t.page("/api/v1/signout-others", { method: "POST", cookie: phone.cookie });
  assert.deepEqual(await others.json(), { ended: 1 });
  assert.equal((await t.page("/api/v1/me", { cookie: laptop.cookie })).status, 401);
  assert.equal((await t.page("/api/v1/me", { cookie: phone.cookie })).status, 200);
});

test("a sign-in lasts while used, refreshes at most daily, and ends after a year unused", async () => {
  const t = setup();
  const { cookie } = await signIn(t);

  t.clock.set(T0 + REFRESH_MS / 2);
  const early = await t.page("/api/v1/me", { cookie });
  assert.equal(early.status, 200);
  assert.equal(early.headers.getSetCookie().length, 0, "no refresh within a day");

  t.clock.set(T0 + 200 * REFRESH_MS);
  const later = await t.page("/api/v1/me", { cookie });
  assert.equal(later.status, 200);
  assert.ok(cookiesOf(later).rambam_session, "cookie refreshed");

  t.clock.set(T0 + 200 * REFRESH_MS + MAX_IDLE_MS - 1000);
  assert.equal((await t.page("/api/v1/me", { cookie })).status, 200, "used within the year");

  t.clock.set(T0 + 200 * REFRESH_MS + 2 * MAX_IDLE_MS);
  assert.equal((await t.page("/api/v1/me", { cookie })).status, 401, "unused for over a year");
});

test("ALLOWED_GITHUB_USERS limits who can sign in", async () => {
  const t = setup({ vars: { ALLOWED_GITHUB_USERS: "Shmuli9, friend" } });
  await signIn(t);
  t.gh.user = { id: 303, login: "stranger" };
  const start = await t.call("/api/v1/auth/github");
  const state = new URL(start.headers.get("Location")).searchParams.get("state");
  const res = await t.call(`/api/v1/auth/github/callback?code=abc&state=${state}`, {
    cookie: `rambam_oauth=${cookiesOf(start).rambam_oauth}`,
  });
  assert.equal(res.status, 403);
  assert.equal(t.env.DATA.keys("index/github/").length, 1);
});

test("DEV_SIGNIN signs in without GitHub on localhost, and shuts the API anywhere else", async () => {
  const t = setup({ vars: { DEV_SIGNIN: "1" } });
  const local = await t.call("/api/v1/auth/github?next=/phase0.html", { origin: "http://localhost:8787" });
  assert.equal(local.status, 302);
  assert.equal(local.headers.get("Location"), "/phase0.html");
  assert.equal(t.calls.length, 0);

  const deployed = await t.call("/api/v1/auth/github");
  assert.equal(deployed.status, 500);
  const me = await t.page("/api/v1/me", { cookie: `rambam_session=${cookiesOf(local).rambam_session}` });
  assert.equal(me.status, 500);
});

test("sign-in fails closed when the GitHub secret is missing", async () => {
  const t = setup({ vars: { GITHUB_CLIENT_SECRET: undefined } });
  assert.equal((await t.call("/api/v1/auth/github")).status, 500);
});

test("anything outside /api is served from the static assets", async () => {
  const t = setup();
  const res = await t.call("/output/rambam_schedule.html");
  assert.equal(await res.text(), "asset");
});
