// The one place the rest of the Worker asks "who is this?". Today: the device sign-in cookie
// that GitHub sign-in hands out. Adding another provider (say Google) changes auth/*, not callers.

import { checkSession } from "./sessions.js";

/** Returns {learnerId, key, refreshCookie?} for a signed-in request, otherwise null. */
export function identify(req, env, now) {
  return checkSession(env.DATA, req, now);
}
