// Small HTTP helpers shared by the API modules: responses, cookies, random tokens, hashing.

export const API_HEADERS = {
  "Cache-Control": "no-store",
  "X-Content-Type-Options": "nosniff",
  "Referrer-Policy": "no-referrer",
  "X-Frame-Options": "DENY",
};

export function json(data, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "Content-Type": "application/json; charset=utf-8" },
  });
}

export function error(status, message) {
  return json({ error: message }, status);
}

/** A 302 to `location`, setting each of `cookies` (Set-Cookie header values). */
export function redirect(location, cookies = []) {
  const res = new Response(null, { status: 302, headers: { Location: String(location) } });
  for (const c of cookies) res.headers.append("Set-Cookie", c);
  return res;
}

/** Returns a copy of `res` with the API headers set and each of `cookies` appended. */
export function finish(res, cookies = []) {
  const out = new Response(res.body, res);
  for (const [k, v] of Object.entries(API_HEADERS)) out.headers.set(k, v);
  for (const c of cookies) out.headers.append("Set-Cookie", c);
  return out;
}

export function parseCookies(req) {
  const out = {};
  for (const part of (req.headers.get("Cookie") || "").split(";")) {
    const i = part.indexOf("=");
    if (i > 0) out[part.slice(0, i).trim()] = part.slice(i + 1).trim();
  }
  return out;
}

/** A Set-Cookie value. Every cookie this app sets is HttpOnly, Secure and SameSite=Lax. */
export function setCookie(name, value, { path, maxAge }) {
  return `${name}=${value}; Path=${path}; Max-Age=${maxAge}; HttpOnly; Secure; SameSite=Lax`;
}

export function base64url(bytes) {
  let s = "";
  for (const b of bytes) s += String.fromCharCode(b);
  return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

export function randomToken(bytes = 32) {
  return base64url(crypto.getRandomValues(new Uint8Array(bytes)));
}

export async function sha256hex(text) {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

export function isLocalhost(url) {
  return ["localhost", "127.0.0.1", "[::1]"].includes(url.hostname);
}
