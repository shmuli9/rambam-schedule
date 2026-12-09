// The rambam Worker. Static files are served straight from the assets; only /api/* runs here.
//
//   GET  /api/v1/auth/github?next=/path     sign in with GitHub (a page navigation)
//   GET  /api/v1/auth/github/callback       GitHub's redirect back: sets the device sign-in cookie
//   GET  /api/v1/me                         {learnerId, login, hasRecord}, or 401
//   POST /api/v1/signout                    ends this device's sign-in
//   POST /api/v1/signout-others             ends every other device's sign-in
//   GET  /api/v1/record                     {version, record} + ETag; 304 with If-None-Match; 404 if none
//   PUT  /api/v1/record                     needs If-Match: <version> or If-None-Match: *; 200 {version};
//                                           412 {version, record} with the current copy
//   GET  /api/v1/backups                    {backups: [{date, completedDays}]}, newest first
//   GET  /api/v1/backups/YYYY-MM-DD         {date, record}; restoring it is a normal PUT
//
// Calls from the page must send X-Requested-With: XMLHttpRequest, and POSTs a same-origin Origin.
// DEV_SIGNIN=1 (local development only) signs in as a test learner without GitHub; the Worker
// refuses every API request if it is on anywhere but localhost.

import { AUTH_PATH, clearStateCookie, finishSignIn, safeNext, startSignIn } from "./auth/github.js";
import { identify } from "./auth/identity.js";
import { clearSessionCookie, createSession, endOtherSessions, endSession } from "./auth/sessions.js";
import { error, finish, isLocalhost, json, redirect } from "./http.js";
import { findOrCreateLearner, getProfile, hasRecord } from "./learners.js";
import { bareEtag, getBackup, getRecord, listBackups, putRecord } from "./record-store.js";
import { MAX_RECORD_BYTES, recordProblems } from "../../app/record.js";

const DEV_GITHUB_USER = { id: 0, login: "dev" };
const BACKUP_PATH = /^\/api\/v1\/backups\/(\d{4}-\d{2}-\d{2})$/;

/** Reads the body as text, or returns null if it is over `max` bytes. */
async function readCapped(req, max) {
  if (Number(req.headers.get("Content-Length") || 0) > max) return null;
  if (!req.body) return "";
  const reader = req.body.getReader();
  const chunks = [];
  let size = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    size += value.byteLength;
    if (size > max) {
      await reader.cancel();
      return null;
    }
    chunks.push(value);
  }
  const all = new Uint8Array(size);
  let at = 0;
  for (const c of chunks) { all.set(c, at); at += c.byteLength; }
  return new TextDecoder().decode(all);
}

const quoted = (version) => `"${version}"`;

async function saveRecord(req, env, session, now) {
  const ifMatch = req.headers.get("If-Match");
  const create = req.headers.get("If-None-Match")?.trim() === "*";
  if (!ifMatch && !create) return error(428, "Send If-Match: <version>, or If-None-Match: * to create");
  const text = await readCapped(req, MAX_RECORD_BYTES);
  if (text === null) return error(413, "Record too large");
  let record;
  try {
    record = JSON.parse(text);
  } catch {
    return error(400, "Body isn't JSON");
  }
  const problems = recordProblems(record);
  if (problems.length) return json({ error: "Invalid Record", problems: problems.slice(0, 20) }, 400);

  const result = await putRecord(env.DATA, session.learnerId, record, { ifMatch, create }, now);
  if (!result.ok) {
    return json({ error: "Changed elsewhere", version: result.current?.version ?? null, record: result.current?.record ?? null }, 412);
  }
  const res = json({ version: result.version });
  res.headers.set("ETag", quoted(result.version));
  return res;
}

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
  if (path === "/api/v1/record" && method === "GET") {
    const current = await getRecord(env.DATA, session.learnerId);
    if (!current) return finish(error(404, "No Record yet"), cookies);
    const etag = quoted(current.version);
    const since = req.headers.get("If-None-Match");
    if (since && bareEtag(since) === current.version) {
      return finish(new Response(null, { status: 304, headers: { ETag: etag } }), cookies);
    }
    const res = json(current);
    res.headers.set("ETag", etag);
    return finish(res, cookies);
  }
  if (path === "/api/v1/record" && method === "PUT") {
    return finish(await saveRecord(req, env, session, now), cookies);
  }
  if (path === "/api/v1/backups" && method === "GET") {
    return finish(json({ backups: await listBackups(env.DATA, session.learnerId) }), cookies);
  }
  const backup = path.match(BACKUP_PATH);
  if (backup && method === "GET") {
    const record = await getBackup(env.DATA, session.learnerId, backup[1]);
    return finish(record ? json({ date: backup[1], record }) : error(404, "No backup for that date"), cookies);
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
