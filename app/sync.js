// Keeps this device's copy and the Learner's Record in step. No DOM here: the page hands in
// callbacks, so the rules can be tested with a fake API and storage.
//
// - A Guest's data stays on the device, under the keys the app has always used.
// - First sign-in on a device: if the Record exists, it wins (the guest data stays where it is).
//   If not, the guest's completed days and settings move in when the learner agrees; otherwise
//   the Record starts from the first-settings rule.
// - Sync a couple of seconds after a change, when the app opens and when it comes back.
// - A device that changed nothing takes the Record as it is. A device with changes saves them on
//   top of the version it last saw; if another device saved first, resolveConflict decides.
// - A sign-in that ended keeps unsaved changes until the same learner signs in again; if someone
//   else signs in, they are discarded (after asking).
// - Signing out removes that learner's data from the device.
// - A Record this page doesn't understand is never shown or overwritten ("needs-update").
//
// Status kinds: guest, syncing, synced, offline, signed-out, needs-update, error.

import { compatible, resolveConflict, sameRecord } from "./record.js";
import { clearLearner, learnerRecord, readGuest, readLearner, writeGuest, writeLearner } from "./device.js";

export const LOST_MESSAGE = "Another device changed your schedule; the change on this device wasn't saved.";
export const SYNC_DELAY_MS = 2000;

/**
 * @param {object} o
 * @param o.api            createApi() or a fake
 * @param o.storage        localStorage or a fake
 * @param o.n              this page's perek count
 * @param o.defaults       {start, effort, wset}: the page's defaults, for a guest with no data
 * @param o.firstSettings  () => schedule settings for a brand-new Record
 * @param o.show           (record) => void: put this Record on the page
 * @param o.status         (status) => void: {kind, login, pending, at}
 * @param o.ask            {moveGuest(nDays): Promise<bool>, discardOther(login): Promise<bool>, notify(text)}
 */
export function createSync({ api, storage, n, defaults, firstSettings, show, status, ask, now = () => Date.now(),
  setTimer = (f, ms) => setTimeout(f, ms), clearTimer = (t) => clearTimeout(t) }) {
  let learner = readLearner(storage);
  let shown = null;
  let state = { kind: learner ? "syncing" : "guest", login: learner?.login ?? null, pending: !!learner?.local };
  let busy = false, again = false, timer = 0;

  const emptyRecord = (settings) => ({ v: 1, n, settings, days: [] });
  const guestRecord = () => readGuest(storage, { n, defaults }) ?? emptyRecord({ ...defaults });
  const persist = () => writeLearner(storage, learner);

  function setStatus(kind, extra = {}) {
    state = { kind, login: learner?.login ?? null, pending: !!learner?.local, ...extra };
    status(state);
  }

  function display(record) {
    if (shown && sameRecord(record, shown)) return;
    shown = record;
    show(record);
  }

  /** Takes the Record as saved now, keeping this device's change if the conflict rule says so. */
  function merge(theirs) {
    const mine = learner.local;
    if (mine) {
      const { record, lost } = resolveConflict(learner.base?.record ?? null, mine, theirs.record);
      learner.local = sameRecord(record, theirs.record) ? null : record;
      learner.base = theirs;
      persist();
      display(record);
      if (lost) ask.notify(LOST_MESSAGE);
    } else {
      learner.base = theirs;
      persist();
      display(theirs.record);
    }
  }

  /** Saves learner.local; returns false if it met a Record this page doesn't understand. */
  async function push() {
    while (learner.local) {
      const record = learner.local;
      try {
        const version = await api.putRecord(record, learner.base?.version ?? null);
        learner.base = { version, record };
        if (learner.local === record) learner.local = null;
        persist();
      } catch (e) {
        if (e.kind !== "conflict") throw e;
        const body = e.body ?? {};
        if (!body.record) {              // the Record was deleted meanwhile: create it again
          learner.base = null;
          continue;
        }
        const theirs = { version: body.version, record: body.record };
        if (!compatible(theirs.record, n)) return false;
        merge(theirs);
      }
    }
    return true;
  }

  async function firstSignIn(me) {
    learner = { learnerId: me.learnerId, login: me.login, base: null, local: null };
    const server = await api.getRecord(null);
    if (server) {
      if (!compatible(server.record, n)) {
        persist();
        return false;
      }
      learner.base = server;
      persist();
      display(server.record);
      return true;
    }
    const guest = readGuest(storage, { n, defaults });
    const move = guest && guest.days.length > 0 && (await ask.moveGuest(guest.days.length));
    learner.local = move ? guest : emptyRecord(firstSettings());
    persist();
    display(learner.local);
    return push();
  }

  async function syncLearner() {
    const got = await api.getRecord(learner.base?.version ?? null);
    if (got === null) {
      // No Record on the server (never saved, or deleted): save this device's copy as a new one.
      learner.local = learnerRecord(learner) ?? emptyRecord(firstSettings());
      learner.base = null;
    } else if (got !== "unchanged") {
      if (!compatible(got.record, n)) return false;
      merge(got);
    }
    return learner.local ? push() : true;
  }

  async function refresh() {
    if (busy) {
      again = true;
      return;
    }
    busy = true;
    clearTimer(timer);
    try {
      setStatus("syncing");
      let me;
      try {
        me = await api.me();
      } catch (e) {
        if (e.kind !== "signed-out") throw e;
        return setStatus(learner ? "signed-out" : "guest");
      }
      if (learner && learner.learnerId !== me.learnerId) {
        // Someone else signed in on this device after the last sign-in ended.
        if (learner.local && !(await ask.discardOther(learner.login))) {
          await api.signOut().catch(() => {});
          return setStatus("signed-out");
        }
        learner = null;
        clearLearner(storage);
      }
      let ok;
      if (!learner) ok = await firstSignIn(me);
      else {
        learner.login = me.login;
        ok = await syncLearner();
      }
      setStatus(ok ? "synced" : "needs-update", ok ? { at: now() } : {});
    } catch (e) {
      const kind = { offline: "offline", "signed-out": "signed-out" }[e.kind] ?? "error";
      setStatus(kind);
    } finally {
      busy = false;
      if (again) {
        again = false;
        refresh();
      }
    }
  }

  /** The page changed something: a tick, an untick, starting over, or schedule settings. */
  function changed(record) {
    shown = record;
    if (!learner) {
      writeGuest(storage, record);
      return;
    }
    learner.local = learner.base && sameRecord(record, learner.base.record) ? null : record;
    persist();
    setStatus(state.kind, state.at ? { at: state.at } : {});
    if (state.kind === "needs-update") return;
    clearTimer(timer);
    timer = setTimer(refresh, SYNC_DELAY_MS);
  }

  return {
    /** The Record to show when the page opens. Call refresh() afterwards to sync. */
    start() {
      let record;
      if (!learner) record = guestRecord();
      else {
        record = learnerRecord(learner);
        if (!compatible(record, n)) record = emptyRecord(firstSettings());
      }
      shown = record;
      status(state);
      return record;
    },

    refresh,
    changed,

    /** Replaces the schedule with `record` (a restored backup or an import) and saves it at once. */
    async replace(record) {
      display(record);
      changed(record);
      if (learner) await refresh();
    },

    async signOut() {
      await api.signOut().catch(() => {});
      learner = null;
      clearLearner(storage);
      display(guestRecord());
      setStatus("guest");
    },

    signOutOthers: () => api.signOutOthers(),
    backups: () => api.backups(),
    backup: (date) => api.backup(date),
    current: () => shown,
    signedIn: () => !!learner,
    status: () => state,
  };
}
