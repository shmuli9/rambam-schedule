// Calls to this site's /api/v1. Every call is same-origin, carries X-Requested-With (the Worker
// requires it) and gives up after a timeout. Failures come back as errors with a `kind`:
//   "signed-out"  401: no valid sign-in on this device
//   "conflict"    412: another device saved first; err.body = {version, record}
//   "offline"     the network failed or timed out
//   "http"        anything else (err.status)

const BASE = "/api/v1";
const TIMEOUT_MS = 15000;

export class ApiError extends Error {
  constructor(kind, status, body) {
    super(`${kind}${status ? ` (${status})` : ""}`);
    this.kind = kind;
    this.status = status;
    this.body = body;
  }
}

export function createApi(fetchImpl = (...a) => fetch(...a)) {
  async function call(path, { method = "GET", headers = {}, body } = {}) {
    const ctrl = typeof AbortController === "function" ? new AbortController() : null;
    const timer = ctrl ? setTimeout(() => ctrl.abort(), TIMEOUT_MS) : 0;
    let res;
    try {
      res = await fetchImpl(BASE + path, {
        method,
        credentials: "same-origin",
        cache: "no-store",
        headers: { "X-Requested-With": "XMLHttpRequest", ...(body ? { "Content-Type": "application/json" } : {}), ...headers },
        body: body === undefined ? undefined : JSON.stringify(body),
        signal: ctrl?.signal,
      });
    } catch {
      throw new ApiError("offline");
    } finally {
      clearTimeout(timer);
    }
    if (res.status === 304) return { status: 304 };
    const data = res.status === 204 ? null : await res.json().catch(() => null);
    if (res.ok) return { status: res.status, data };
    if (res.status === 401) throw new ApiError("signed-out", 401);
    if (res.status === 412) throw new ApiError("conflict", 412, data);
    throw new ApiError("http", res.status, data);
  }

  return {
    me: () => call("/me").then((r) => r.data),
    /** Returns {version, record}, null if there is none, or "unchanged" when `since` is current. */
    getRecord: async (since) => {
      try {
        const r = await call("/record", { headers: since ? { "If-None-Match": `"${since}"` } : {} });
        return r.status === 304 ? "unchanged" : r.data;
      } catch (e) {
        if (e.kind === "http" && e.status === 404) return null;
        throw e;
      }
    },
    /** Saves the Record on top of `version` (or creates it when version is null). Returns the new version. */
    putRecord: (record, version) =>
      call("/record", {
        method: "PUT",
        headers: version ? { "If-Match": `"${version}"` } : { "If-None-Match": "*" },
        body: record,
      }).then((r) => r.data.version),
    backups: () => call("/backups").then((r) => r.data.backups),
    backup: (date) => call(`/backups/${date}`).then((r) => r.data.record),
    signOut: () => call("/signout", { method: "POST" }),
    signOutOthers: () => call("/signout-others", { method: "POST" }).then((r) => r.data.ended),
    signInUrl: (next) => `${BASE}/auth/github?next=${encodeURIComponent(next)}`,
  };
}
