// "Sign in with GitHub": the OAuth web flow, run by the Worker.
// No scopes are requested, so GitHub's consent screen offers only public profile information.
// The GitHub token is used once, to read the user's id and login, and is never stored.

import { base64url, parseCookies, randomToken, redirect, setCookie } from "../http.js";

export const AUTH_PATH = "/api/v1/auth/github";
const STATE_COOKIE = "rambam_oauth";
const AUTHORIZE_URL = "https://github.com/login/oauth/authorize";
const TOKEN_URL = "https://github.com/login/oauth/access_token";
const USER_URL = "https://api.github.com/user";
const USER_AGENT = "rambam-yad";

/** Only same-origin paths may be returned to after signing in. */
export function safeNext(next) {
  return typeof next === "string" && /^\/(?![/\\])/.test(next) && !/[\x00-\x1f\\]/.test(next) ? next : "/";
}

export function clearStateCookie() {
  return setCookie(STATE_COOKIE, "", { path: AUTH_PATH, maxAge: 0 });
}

const callbackUrl = (url) => `${url.origin}${AUTH_PATH}/callback`;

/** Sends the browser to GitHub, remembering `state` and `next` in a short-lived cookie. */
export function startSignIn(req, env) {
  const url = new URL(req.url);
  const state = randomToken(16);
  const next = safeNext(url.searchParams.get("next"));
  const authorize = new URL(AUTHORIZE_URL);
  authorize.searchParams.set("client_id", env.GITHUB_CLIENT_ID);
  authorize.searchParams.set("redirect_uri", callbackUrl(url));
  authorize.searchParams.set("state", state);
  authorize.searchParams.set("allow_signup", "true");
  const cookie = setCookie(STATE_COOKIE, `${state}.${base64url(new TextEncoder().encode(next))}`, {
    path: AUTH_PATH,
    maxAge: 600,
  });
  return redirect(authorize, [cookie]);
}

function decodeNext(encoded) {
  try {
    const bin = atob(encoded.replace(/-/g, "+").replace(/_/g, "/"));
    return safeNext(new TextDecoder().decode(Uint8Array.from(bin, (c) => c.charCodeAt(0))));
  } catch {
    return "/";
  }
}

/**
 * Handles GitHub's redirect back.
 * Returns {ok: true, github: {id, login}, next} or {ok: false, status, message}.
 */
export async function finishSignIn(req, env, fetchImpl) {
  const url = new URL(req.url);
  const [state, encodedNext] = (parseCookies(req)[STATE_COOKIE] || "").split(".");
  if (!state || state !== url.searchParams.get("state")) {
    return { ok: false, status: 400, message: "Sign-in expired or was started elsewhere. Please try again." };
  }
  if (url.searchParams.get("error")) {
    return { ok: false, status: 400, message: "GitHub sign-in was cancelled." };
  }
  const code = url.searchParams.get("code");
  if (!code) return { ok: false, status: 400, message: "GitHub didn't return a sign-in code." };

  const tokenRes = await fetchImpl(TOKEN_URL, {
    method: "POST",
    headers: { Accept: "application/json", "Content-Type": "application/json", "User-Agent": USER_AGENT },
    body: JSON.stringify({
      client_id: env.GITHUB_CLIENT_ID,
      client_secret: env.GITHUB_CLIENT_SECRET,
      code,
      redirect_uri: callbackUrl(url),
    }),
  });
  const tokenBody = tokenRes.ok ? await tokenRes.json().catch(() => ({})) : {};
  if (!tokenBody.access_token) return { ok: false, status: 502, message: "GitHub refused the sign-in." };

  const userRes = await fetchImpl(USER_URL, {
    headers: {
      Authorization: `Bearer ${tokenBody.access_token}`,
      Accept: "application/vnd.github+json",
      "X-GitHub-Api-Version": "2022-11-28",
      "User-Agent": USER_AGENT,
    },
  });
  const user = userRes.ok ? await userRes.json().catch(() => ({})) : {};
  if (!Number.isSafeInteger(user.id) || user.id <= 0 || typeof user.login !== "string" || !user.login) {
    return { ok: false, status: 502, message: "Couldn't read your GitHub account." };
  }
  return { ok: true, github: { id: user.id, login: user.login }, next: decodeNext(encodedNext || "") };
}
