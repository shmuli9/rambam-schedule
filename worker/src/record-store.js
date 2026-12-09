// Each learner's Record in R2, saved with compare-and-swap, plus a daily backup.
//
//   learners/<learnerId>/record.json      the Record; its R2 ETag is its version
//   backups/<learnerId>/<YYYY-MM-DD>.json  the Record as it stood at the end of that (UTC) day;
//                                          a bucket lifecycle rule deletes it after 90 days
//
// This is the only file that knows the Record lives in R2.

const recordKey = (learnerId) => `learners/${learnerId}/record.json`;
const backupsPrefix = (learnerId) => `backups/${learnerId}/`;
const backupKey = (learnerId, date) => `${backupsPrefix(learnerId)}${date}.json`;
const utcDate = (now) => new Date(now).toISOString().slice(0, 10);

/** Cloudflare can weaken ETags on compressed responses; R2 wants the bare value. */
export function bareEtag(value) {
  return String(value).trim().replace(/^W\//, "").replace(/^"(.*)"$/, "$1");
}

/** Returns {record, version}, or null if the learner has no Record yet. */
export async function getRecord(bucket, learnerId) {
  const obj = await bucket.get(recordKey(learnerId));
  return obj ? { record: await obj.json(), version: obj.etag } : null;
}

/**
 * Saves the Record if it is still at `ifMatch` (or, with `create`, if there is none yet).
 * Returns {ok: true, version} or {ok: false, current: {record, version} | null}.
 */
export async function putRecord(bucket, learnerId, record, { ifMatch, create }, now) {
  const body = JSON.stringify(record);
  const onlyIf = create ? { etagDoesNotMatch: "*" } : { etagMatches: bareEtag(ifMatch) };
  const saved = await bucket.put(recordKey(learnerId), body, {
    onlyIf,
    httpMetadata: { contentType: "application/json" },
  });
  if (!saved) return { ok: false, current: await getRecord(bucket, learnerId) };
  // Every save rewrites today's backup, so each backup is that day's final state.
  await bucket.put(backupKey(learnerId, utcDate(now)), body, {
    httpMetadata: { contentType: "application/json" },
    customMetadata: { completedDays: String(record.days.length) },
  });
  return { ok: true, version: saved.etag };
}

/** Returns [{date, completedDays}], newest first. */
export async function listBackups(bucket, learnerId) {
  const out = [];
  let cursor;
  do {
    const page = await bucket.list({ prefix: backupsPrefix(learnerId), cursor, include: ["customMetadata"] });
    for (const o of page.objects) {
      const date = o.key.slice(backupsPrefix(learnerId).length, -".json".length);
      out.push({ date, completedDays: Number(o.customMetadata?.completedDays ?? NaN) });
    }
    cursor = page.truncated ? page.cursor : undefined;
  } while (cursor);
  return out.sort((a, b) => (a.date < b.date ? 1 : -1));
}

/** Returns that day's backup of the Record, or null. */
export async function getBackup(bucket, learnerId, date) {
  const obj = await bucket.get(backupKey(learnerId, date));
  return obj ? obj.json() : null;
}
