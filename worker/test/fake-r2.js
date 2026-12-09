// An in-memory stand-in for an R2 bucket binding: just the calls the Worker makes
// (get, head, put with onlyIf, delete, list), with R2's semantics for each.

let etagCounter = 0;

class FakeObject {
  constructor(key, value, etag) {
    this.key = key;
    this.value = value;
    this.etag = etag;
    this.httpEtag = `"${etag}"`;
  }
  async text() { return this.value; }
  async json() { return JSON.parse(this.value); }
}

export class FakeR2 {
  constructor() { this.objects = new Map(); }

  async get(key) { return this.objects.get(key) ?? null; }

  async head(key) { return this.objects.get(key) ?? null; }

  async put(key, value, options = {}) {
    const current = this.objects.get(key);
    const only = options.onlyIf ?? {};
    if (only.etagDoesNotMatch === "*" && current) return null;
    if (only.etagMatches !== undefined && (!current || current.etag !== only.etagMatches)) return null;
    const obj = new FakeObject(key, typeof value === "string" ? value : String(value), `etag${++etagCounter}`);
    this.objects.set(key, obj);
    return obj;
  }

  async delete(keys) {
    for (const k of Array.isArray(keys) ? keys : [keys]) this.objects.delete(k);
  }

  async list({ prefix = "", cursor, limit = 1000 } = {}) {
    const all = [...this.objects.keys()].filter((k) => k.startsWith(prefix)).sort();
    const start = cursor ? Number(cursor) : 0;
    const page = all.slice(start, start + limit);
    const truncated = start + limit < all.length;
    return { objects: page.map((key) => ({ key })), truncated, cursor: truncated ? String(start + limit) : undefined };
  }

  keys(prefix = "") { return [...this.objects.keys()].filter((k) => k.startsWith(prefix)); }
}
