// A learner's Record: their schedule settings and completed days, as one JSON document.
// Pure functions, shared by the page (app/*) and the Worker (worker/src/*).
//
//   {
//     "v": 1,                 // Record format
//     "n": 1022,              // number of perakim the completed days refer to
//     "settings": { "start": "2026-10-12", "effort": 788, "wset": "hand" },
//     "days": [ { "iso": "2026-10-12", "items": [[perekIndex, firstUnit, lastUnit], ...] }, ... ]
//   }

export const RECORD_VERSION = 1;
export const MAX_RECORD_BYTES = 256 * 1024;
const MAX_DAYS = 5000;
const MAX_ITEMS_PER_DAY = 100;
const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;
const WSET_ID = /^[a-z0-9-]{1,32}$/;

const isInt = (x) => Number.isInteger(x);
const isPlainObject = (x) => x !== null && typeof x === "object" && !Array.isArray(x);

function isRealDate(s) {
  if (typeof s !== "string" || !ISO_DATE.test(s)) return false;
  const d = new Date(`${s}T00:00:00Z`);
  return !Number.isNaN(d.getTime()) && d.toISOString().slice(0, 10) === s;
}

function onlyKeys(obj, keys, where, problems) {
  for (const k of Object.keys(obj)) if (!keys.includes(k)) problems.push(`${where}: unknown field "${k}"`);
}

/** Returns a list of problems with `record`; an empty list means it is a valid Record. */
export function recordProblems(record) {
  const problems = [];
  if (!isPlainObject(record)) return ["not an object"];
  onlyKeys(record, ["v", "n", "settings", "days"], "record", problems);
  if (record.v !== RECORD_VERSION) problems.push(`v must be ${RECORD_VERSION}`);
  if (!isInt(record.n) || record.n < 1 || record.n > 100000) problems.push("n must be a positive whole number");

  const s = record.settings;
  if (!isPlainObject(s)) problems.push("settings must be an object");
  else {
    onlyKeys(s, ["start", "effort", "wset"], "settings", problems);
    if (!isRealDate(s.start)) problems.push("settings.start must be a date (YYYY-MM-DD)");
    if (typeof s.effort !== "number" || !Number.isFinite(s.effort) || s.effort < 50 || s.effort > 20000) {
      problems.push("settings.effort must be a number from 50 to 20000");
    }
    if (typeof s.wset !== "string" || !WSET_ID.test(s.wset)) problems.push("settings.wset must be a difficulty set id");
  }

  if (!Array.isArray(record.days)) problems.push("days must be a list");
  else {
    if (record.days.length > MAX_DAYS) problems.push(`days: at most ${MAX_DAYS}`);
    let previous = "";
    record.days.forEach((day, i) => {
      const at = `days[${i}]`;
      if (!isPlainObject(day)) return problems.push(`${at} must be an object`);
      onlyKeys(day, ["iso", "items"], at, problems);
      if (!isRealDate(day.iso)) problems.push(`${at}.iso must be a date (YYYY-MM-DD)`);
      else if (day.iso <= previous) problems.push(`${at}.iso must come after the day before it`);
      else previous = day.iso;
      if (!Array.isArray(day.items) || day.items.length < 1 || day.items.length > MAX_ITEMS_PER_DAY) {
        return problems.push(`${at}.items must be a list of 1 to ${MAX_ITEMS_PER_DAY} entries`);
      }
      day.items.forEach((item, j) => {
        const ok = Array.isArray(item) && item.length === 3 && item.every((x) => isInt(x) && x >= 0) &&
          (!isInt(record.n) || item[0] < record.n) && item[1] <= item[2];
        if (!ok) problems.push(`${at}.items[${j}] must be [perekIndex, firstUnit, lastUnit]`);
      });
    });
  }
  return problems;
}

/**
 * Builds a Record from the old app's completed days ({n, t, days}, as kept in localStorage under
 * rambam-yad-progress-v1 and in the gist's rambam-progress.json). The old app never synced
 * schedule settings, so they are passed in; `start` defaults to the first completed day.
 */
export function recordFromOldProgress(old, { start, effort, wset }) {
  if (!isPlainObject(old) || !Array.isArray(old.days)) throw new Error("Not progress from the old app");
  const record = {
    v: RECORD_VERSION,
    n: old.n,
    settings: { start: start ?? old.days[0]?.iso, effort: Number(effort), wset },
    days: old.days.map((d) => ({ iso: d.iso, items: d.items })),
  };
  const problems = recordProblems(record);
  if (problems.length) throw new Error(`The old progress doesn't make a valid Record: ${problems.slice(0, 3).join("; ")}`);
  return record;
}
