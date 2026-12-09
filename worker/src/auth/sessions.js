// Device sign-ins. After signing in with GitHub, a device holds the cookie
// `rambam_session=<learnerId>.<token>`. R2 keeps only the token's hash, under
// learners/<learnerId>/sessions/<sha256(token)>, with {created, lastUsed}.
// A sign-in ends after a year without use; lastUsed and the cookie are refreshed at most daily.

import { parseCookies, randomToken, setCookie, sha256hex } from "../http.js";

export const SESSION_COOKIE = "rambam_session";
const DAY = 24 * 60 * 60 * 1000;
export const MAX_IDLE_MS = 365 * DAY;
export const REFRESH_MS = DAY;
const COOKIE_MAX_AGE = 400 * 24 * 60 * 60; // browsers cap cookie lifetimes at 400 days
const LEARNER_ID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const TOKEN = /^[A-Za-z0-9_-]{43}$/;

const sessionsPrefix = (learnerId) => `learners/${learnerId}/sessions/`;
const sessionCookie = (value) => setCookie(SESSION_COOKIE, value, { path: "/api", maxAge: COOKIE_MAX_AGE });

export function clearSessionCookie() {
  return setCookie(SESSION_COOKIE, "", { path: "/api", maxAge: 0 });
}

/** Starts a device sign-in for the learner. Returns the Set-Cookie value. */
export async function createSession(bucket, learnerId, now) {
  const token = randomToken(32);
  const key = sessionsPrefix(learnerId) + (await sha256hex(token));
  await bucket.put(key, JSON.stringify({ created: now, lastUsed: now }));
  return sessionCookie(`${learnerId}.${token}`);
}

/**
 * Checks the request's sign-in cookie.
 * Returns {learnerId, key, refreshCookie?}, or null if there is no valid sign-in.
 */
export async function checkSession(bucket, req, now) {
  const value = parseCookies(req)[SESSION_COOKIE];
  if (!value) return null;
  const [learnerId, token, extra] = value.split(".");
  if (extra !== undefined || !LEARNER_ID.test(learnerId ?? "") || !TOKEN.test(token ?? "")) return null;

  const key = sessionsPrefix(learnerId) + (await sha256hex(token));
  const obj = await bucket.get(key);
  if (!obj) return null;
  const data = await obj.json();
  if (now - data.lastUsed > MAX_IDLE_MS) {
    await bucket.delete(key);
    return null;
  }
  const session = { learnerId, key };
  if (now - data.lastUsed > REFRESH_MS) {
    await bucket.put(key, JSON.stringify({ ...data, lastUsed: now }));
    session.refreshCookie = sessionCookie(value);
  }
  return session;
}

export async function endSession(bucket, session) {
  await bucket.delete(session.key);
}

/** Ends every sign-in of this learner except `session`. Returns how many were ended. */
export async function endOtherSessions(bucket, session) {
  const others = [];
  let cursor;
  do {
    const page = await bucket.list({ prefix: sessionsPrefix(session.learnerId), cursor });
    for (const o of page.objects) if (o.key !== session.key) others.push(o.key);
    cursor = page.truncated ? page.cursor : undefined;
  } while (cursor);
  for (let i = 0; i < others.length; i += 1000) await bucket.delete(others.slice(i, i + 1000));
  return others.length;
}
