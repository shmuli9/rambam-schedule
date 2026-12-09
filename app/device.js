// What this device keeps, in localStorage, kept apart for the Guest and the signed-in Learner.
//
// Guest (never signed in, or signed out): the same keys the app has always used, so an existing
// device's ticks carry on as guest data:
//   rambam-yad-progress-v1  {n, days}
//   rambam-yad-prefs-v1     {effort, start, wset}
// Signed-in Learner:
//   rambam-yad-learner-v1   {learnerId, login, base: {version, record} | null, local: Record | null}
//     base   the Record as this device last synced it
//     local  this device's copy when it has changes not yet saved (null when in step with base)

import { RECORD_VERSION } from "./record.js";

export const KEYS = {
  guestProgress: "rambam-yad-progress-v1",
  guestPrefs: "rambam-yad-prefs-v1",
  learner: "rambam-yad-learner-v1",
};

function read(storage, key) {
  try {
    return JSON.parse(storage.getItem(key) || "null");
  } catch {
    return null;
  }
}

function write(storage, key, value) {
  try {
    if (value === null) storage.removeItem(key);
    else storage.setItem(key, JSON.stringify(value));
  } catch {
    /* storage full or blocked: the page still works for this visit */
  }
}

/**
 * The guest's Record, built from the old keys, or null if this device has no guest data.
 * Completed days made for a different perek list are left out.
 */
export function readGuest(storage, { n, defaults }) {
  const progress = read(storage, KEYS.guestProgress);
  const prefs = read(storage, KEYS.guestPrefs);
  if (!progress && !prefs) return null;
  const effort = parseFloat(prefs?.effort);
  return {
    v: RECORD_VERSION,
    n,
    settings: {
      start: /^\d{4}-\d{2}-\d{2}$/.test(prefs?.start || "") ? prefs.start : defaults.start,
      effort: effort >= 50 && effort <= 20000 ? effort : defaults.effort,
      wset: typeof prefs?.wset === "string" && prefs.wset ? prefs.wset : defaults.wset,
    },
    days: progress && progress.n === n && Array.isArray(progress.days) ? progress.days : [],
  };
}

export function writeGuest(storage, record) {
  write(storage, KEYS.guestProgress, record.days.length ? { n: record.n, days: record.days } : null);
  write(storage, KEYS.guestPrefs, {
    effort: String(record.settings.effort),
    start: record.settings.start,
    wset: record.settings.wset,
  });
}

export function readLearner(storage) {
  const s = read(storage, KEYS.learner);
  return s && typeof s.learnerId === "string" ? s : null;
}

export function writeLearner(storage, state) {
  write(storage, KEYS.learner, state);
}

export function clearLearner(storage) {
  write(storage, KEYS.learner, null);
}

/** The Record this Learner's device shows: its unsaved copy, else what it last synced. */
export function learnerRecord(state) {
  return state.local ?? state.base?.record ?? null;
}
