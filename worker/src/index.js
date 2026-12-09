// The rambam Worker. Static files are served straight from the assets; only /api/* runs here.
//
//   GET  /api/v1/auth/github?next=/path     sign in with GitHub (a page navigation)
//   GET  /api/v1/auth/github/callback       GitHub's redirect back: sets the device sign-in cookie
//   GET  /api/v1/me                         {learnerId, login, hasRecord}, or 401
//   POST /api/v1/signout                    ends this device's sign-in
//   POST /api/v1/signout-others             ends every other device's sign-in
//
// Calls from the page must send X-Requested-With: XMLHttpRequest, and POSTs a same-origin Origin.
// DEV_SIGNIN=1 (local development only) signs in as a test learner without GitHub; the Worker
// refuses every API request if it is on anywhere but localhost.

import { AUTH_PATH, clearStateCookie, finishSignIn, safeNext, startSignIn } from "./auth/github.js";
import { identify } from "./auth/identity.js";
import { clearSessionCookie, createSession, endOtherSessions, endSession } from "./auth/sessions.js";
import { error, finish, isLocalhost, json, redirect } from "./http.js";
import { findOrCreateLearner, getProfile, hasRecord } from "./learners.js";

const DEV_GITHUB_USER = { id: 0, login: "dev" };

function allowed(env, login) {
  const list = (env.ALLOWED_GITHUB_USERS || "").split(",").map((s) => s.trim().toLowerCase()).filter(Boolean);
  return list.length === 0 || list.includes(login.toLowerCase());
}

async function signedIn(env, github, next, now) {
  const learner = await findOrCreateLearner(env.DATA, github, now);
  const cookie = await createSession(env.DATA, learner.learnerId, now);
  return redirect(next, [cookie, clearStateCookie()]);
}

async function api(req, env, url, fetchImpl, now) {
  if (env.DEV_SIGNIN === "1" && !isLocalhost(url)) return error(500, "DEV_SIGNIN must never be on outside localhost");
  const { pathname: path } = url;
  const method = req.method;

  if (path === AUTH_PATH && method === "GET") {
    if (env.DEV_SIGNIN === "1") return signedIn(env, DEV_GITHUB_USER, safeNext(url.searchParams.get("next")), now);
    if (!env.GITHUB_CLIENT_ID || !env.GITHUB_CLIENT_SECRET) return error(500, "GitHub sign-in isn't configured");
    return startSignIn(req, env);
  }
  if (path === `${AUTH_PATH}/callback` && method === "GET") {
    const result = await finishSignIn(req, env, fetchImpl);
    if (!result.ok) return finish(error(result.status, result.message), [clearStateCookie()]);
    if (!allowed(env, result.github.login)) {
      return finish(error(403, "This GitHub account isn't allowed to sign in."), [clearStateCookie()]);
    }
    return signedIn(env, result.github, result.next, now);
  }

  // Everything else is called by the page itself.
  if (req.headers.get("X-Requested-With") !== "XMLHttpRequest") return error(400, "Missing X-Requested-With");
  if (method !== "GET" && method !== "HEAD" && req.headers.get("Origin") !== url.origin) {
    return error(403, "Cross-origin request refused");
  }
  const session = await identify(req, env, now);
  if (!session) return finish(error(401, "Not signed in"), [clearSessionCookie()]);
  const cookies = session.refreshCookie ? [session.refreshCookie] : [];

  if (path === "/api/v1/me" && method === "GET") {
    const profile = await getProfile(env.DATA, session.learnerId);
    const body = {
      learnerId: session.learnerId,
      login: profile?.github?.login ?? null,
      hasRecord: await hasRecord(env.DATA, session.learnerId),
    };
    return finish(json(body), cookies);
  }
  if (path === "/api/v1/signout" && method === "POST") {
    await endSession(env.DATA, session);
    return finish(new Response(null, { status: 204 }), [clearSessionCookie()]);
  }
  if (path === "/api/v1/signout-others" && method === "POST") {
    const ended = await endOtherSessions(env.DATA, session);
    return finish(json({ ended }), cookies);
  }
  return finish(error(404, "Not found"), cookies);
}

export async function handle(req, env, deps = {}) {
  const url = new URL(req.url);
  if (!url.pathname.startsWith("/api/")) {
    // Reached only when no asset matched the path exactly (html_handling = "none").
    if (url.pathname.endsWith("/")) {
      url.pathname += "index.html";
      return env.ASSETS.fetch(new Request(url, req));
    }
    return env.ASSETS.fetch(req);
  }
  const fetchImpl = deps.fetch ?? fetch;
  const now = deps.now ? deps.now() : Date.now();
  let res;
  try {
    res = await api(req, env, url, fetchImpl, now);
  } catch (err) {
    console.error(err);
    res = error(500, "Internal error");
  }
  return finish(res);
}

export default {
  fetch: (req, env) => handle(req, env),
};
