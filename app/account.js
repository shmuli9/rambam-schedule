// The account menu, and the glue between the schedule page and app/sync.js.
//
// The page (generate_schedule.py) loads this with import('../app/account.js') and calls
// attach(); from then on it hands every change to sync.changed(record), and puts on screen
// whatever Record sync hands back through page.show(record).

import { createApi } from "./api.js";
import { createSync } from "./sync.js";
import { compatible, recordFromOldProgress } from "./record.js";
import { gistIdFrom, readOldProgress } from "./gist.js";

const CSS = `
  .acct-panel { flex-basis: 100%; max-height: min(70vh, 520px); overflow: auto; font-size: 14px;
    border: 1px solid #c9d3dd; background: #f7f9fb; border-radius: 8px; padding: 12px 14px; line-height: 1.4; }
  .acct-panel h3 { margin: 0 0 6px; font-size: 15px; }
  .acct-panel p { margin: 6px 0; }
  .acct-panel .muted { color: #555; }
  .acct-panel .row { display: flex; flex-wrap: wrap; gap: 8px; margin: 10px 0 0; }
  .acct-panel button { min-height: 36px; }
  .acct-panel input[type=url] { flex: 1 1 220px; min-width: 0; padding: 6px 8px; border: 1px solid #bbb;
    border-radius: 4px; font-size: 14px; }
  .acct-panel ul { list-style: none; margin: 8px 0 0; padding: 0; max-height: 220px; overflow: auto; }
  .acct-panel li { margin: 4px 0; }
  .acct-panel li button { width: 100%; text-align: left; }
  .acct-panel .err { color: #a4262c; }
  .acct-notice { position: fixed; left: 50%; transform: translateX(-50%); z-index: 50;
    bottom: calc(80px + env(safe-area-inset-bottom, 0px)); max-width: min(92vw, 520px);
    background: #222; color: #fff; padding: 10px 14px; border-radius: 8px; font-size: 14px;
    box-shadow: 0 4px 16px rgba(0,0,0,.3); cursor: pointer; }
`;

const two = (x) => String(x).padStart(2, "0");
const clock = (t) => { const d = new Date(t); return `${d.getHours()}:${two(d.getMinutes())}`; };
const prettyDay = (iso) => new Date(`${iso}T00:00:00Z`)
  .toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });

function el(tag, props = {}, ...children) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === "onclick") e.addEventListener("click", v);
    else if (k in e) e[k] = v;
    else e.setAttribute(k, v);
  }
  for (const c of children) if (c != null && c !== false) e.append(c);
  return e;
}

/** The account button's label for a sync status. */
export function buttonLabel(s) {
  switch (s.kind) {
    case "guest": return "Sign in";
    case "syncing": return "Syncing…";
    case "synced": return s.pending ? "Saving…" : `✓ Synced ${clock(s.at)}`;
    case "offline": return s.pending ? "Offline, will sync" : "Offline";
    case "signed-out": return "Sign in again";
    case "needs-update": return "Update the app";
    default: return "Sync failed";
  }
}

function statusLine(s) {
  switch (s.kind) {
    case "syncing": return "Syncing…";
    case "synced": return s.pending ? "Saving your latest change…" : `Synced at ${clock(s.at)}.`;
    case "offline": return s.pending ? "Offline. Your changes are kept on this device and sync when you're back online." : "Offline.";
    case "signed-out": return s.pending
      ? "Your sign-in on this device has ended. Your changes here are kept; sign in again to sync them."
      : "Your sign-in on this device has ended. Sign in again to sync.";
    case "needs-update": return "Your schedule was saved by a newer version of the app. Close the app and open it again to update it; until then nothing on this device is saved.";
    case "error": return "Syncing failed. It will try again the next time you open the app.";
    default: return "";
  }
}

/**
 * @param page {n, defaults, firstSettings(), show(record), button: Element, host: Element}
 * @returns the sync object (start, refresh, changed, ...)
 */
export function attach(page) {
  document.head.append(el("style", { textContent: CSS }));
  const panel = el("div", { className: "acct-panel", hidden: true });
  page.host.append(panel);
  const api = createApi();
  let notice = null;

  function notify(text) {
    notice?.remove();
    notice = el("div", { className: "acct-notice", role: "status", textContent: text, onclick: () => notice.remove() });
    document.body.append(notice);
    setTimeout(() => notice?.remove(), 8000);
  }

  const sync = createSync({
    api,
    storage: window.localStorage,
    n: page.n,
    defaults: page.defaults,
    firstSettings: page.firstSettings,
    show: page.show,
    status: (s) => {
      page.button.textContent = buttonLabel(s);
      page.button.classList.toggle("primary", s.kind === "guest" || s.kind === "signed-out");
      if (!panel.hidden) render();
    },
    ask: {
      moveGuest: async (k) => confirm(`This device has ${k} completed day${k === 1 ? "" : "s"} from before you signed in. ` +
        "Move them, with this device's schedule settings, into your Record?\n\nCancel starts your Record afresh; " +
        "they stay on this device for when you're signed out."),
      discardOther: async (login) => confirm(`${login ?? "The last person signed in here"} has changes on this device ` +
        "that were never saved. Discard them and continue with the account you just signed in with?\n\n" +
        "Cancel signs that account out again."),
      notify,
    },
  });

  const signIn = () => { location.href = api.signInUrl(location.pathname + location.search); };

  // ---- the panel ---------------------------------------------------------------------------
  let view = "main";            // main | restore | import
  let viewState = {};

  function render() {
    const s = sync.status();
    panel.replaceChildren(...(view === "restore" ? restoreView() : view === "import" ? importView() : mainView(s)));
  }

  function mainView(s) {
    if (s.kind === "guest") {
      return [
        el("h3", {}, "Your schedule, on every device"),
        el("p", {}, "Sign in with GitHub to keep your completed days and settings, and pick them up on your phone, laptop or anywhere else."),
        el("p", { className: "muted" }, "Without signing in, everything stays in this browser only."),
        el("div", { className: "row" }, el("button", { className: "primary", onclick: signIn }, "Sign in with GitHub")),
      ];
    }
    const empty = (sync.current()?.days.length ?? 0) === 0;
    const out = [
      el("h3", {}, s.login ? `Signed in as ${s.login}` : "Signed in"),
      el("p", { className: s.kind === "error" || s.kind === "needs-update" ? "err" : "muted" }, statusLine(s)),
    ];
    if (s.kind === "signed-out") out.push(el("div", { className: "row" }, el("button", { className: "primary", onclick: signIn }, "Sign in with GitHub")));
    if (s.kind !== "needs-update") {
      out.push(el("div", { className: "row" },
        el("button", { onclick: () => { view = "restore"; viewState = {}; render(); loadBackups(); } }, "Restore a backup"),
        empty && el("button", { onclick: () => { view = "import"; viewState = {}; render(); } }, "Import from my old gist"),
        el("button", { onclick: download }, "Download my data")));
    }
    out.push(el("div", { className: "row" },
      el("button", { onclick: signOutOthers }, "Sign out all other devices"),
      el("button", { onclick: signOut }, "Sign out")));
    if (viewState.message) out.push(el("p", { className: "muted" }, viewState.message));
    return out;
  }

  function back() { view = "main"; viewState = {}; render(); }

  // ---- restore -----------------------------------------------------------------------------
  async function loadBackups() {
    try {
      viewState = { backups: await sync.backups() };
    } catch {
      viewState = { error: "Couldn't load your backups. Check you're online and try again." };
    }
    if (view === "restore") render();
  }

  function restoreView() {
    const out = [el("h3", {}, "Restore a backup"),
      el("p", { className: "muted" }, "Each day keeps your schedule as it was at the end of that day, for 90 days. " +
        "Restoring brings back both the completed days and the schedule settings.")];
    if (viewState.error) out.push(el("p", { className: "err" }, viewState.error));
    else if (!viewState.backups) out.push(el("p", {}, "Loading…"));
    else if (!viewState.backups.length) out.push(el("p", {}, "No backups yet. One is kept for each day you make a change."));
    else out.push(el("ul", {}, ...viewState.backups.map((b) => el("li", {}, el("button", { onclick: () => restore(b) },
      `${prettyDay(b.date)}: ${b.completedDays ?? "?"} completed day${b.completedDays === 1 ? "" : "s"}`)))));
    out.push(el("div", { className: "row" }, el("button", { onclick: back }, "Back")));
    return out;
  }

  async function restore(b) {
    if (!confirm(`Restore your schedule as it was at the end of ${prettyDay(b.date)}? ` +
      "This replaces your completed days and schedule settings on all your devices.")) return;
    try {
      const record = await sync.backup(b.date);
      if (!compatible(record, page.n)) throw new Error("This backup was made by a different version of the app.");
      await sync.replace(record);
      view = "main";
      viewState = { message: `Restored ${prettyDay(b.date)}.` };
    } catch (e) {
      viewState = { ...viewState, error: e.message?.startsWith("This") ? e.message : "Couldn't restore that backup. Try again." };
    }
    render();
  }

  // ---- import from the old app's gist ------------------------------------------------------
  function importView() {
    const input = el("input", { type: "url", placeholder: "https://gist.github.com/you/…", value: viewState.link ?? "",
      autocapitalize: "off", spellcheck: false });
    const out = [el("h3", {}, "Import from my old gist"),
      el("p", { className: "muted" }, "Paste the link of the private gist the old app synced to. " +
        "Find it at gist.github.com, signed in to GitHub: it holds rambam-progress.json. The gist itself isn't changed."),
      el("div", { className: "row" }, input, el("button", { onclick: () => readGist(input.value) }, "Read it"))];
    if (viewState.error) out.push(el("p", { className: "err" }, viewState.error));
    if (viewState.busy) out.push(el("p", {}, "Reading…"));
    if (viewState.record) {
      const d = viewState.record.days, k = d.length;
      const settings = viewState.record.settings;
      out.push(el("p", {}, `${k} completed day${k === 1 ? "" : "s"}, ${prettyDay(d[0].iso)} – ${prettyDay(d[k - 1].iso)}. ` +
        `Your schedule would start on ${prettyDay(settings.start)}, at ${settings.effort} effort/day, with the difficulty set shown on the page now.`),
        el("div", { className: "row" }, el("button", { className: "primary", onclick: importNow }, "Move them into my Record")));
    }
    out.push(el("div", { className: "row" }, el("button", { onclick: back }, "Back")));
    return out;
  }

  async function readGist(link) {
    const id = gistIdFrom(link);
    viewState = { link };
    if (!id) {
      viewState.error = "That isn't a gist link. It looks like https://gist.github.com/<you>/<a long code>.";
      return render();
    }
    viewState.busy = true;
    render();
    try {
      const old = await readOldProgress(id);
      if (old?.n !== page.n) throw new Error("That progress was made for a different list of perakim, so it can't be imported as it is.");
      if (!old.days?.length) throw new Error("That gist has no completed days.");
      const { effort, wset } = sync.current().settings;
      viewState = { link, record: recordFromOldProgress(old, { effort, wset }) };
    } catch (e) {
      viewState = { link, error: e.message };
    }
    render();
  }

  async function importNow() {
    if ((sync.current()?.days.length ?? 0) > 0) {
      viewState = { error: "Your Record already has completed days, so nothing was imported." };
      return render();
    }
    await sync.replace(viewState.record);
    view = "main";
    viewState = { message: `Imported ${viewState.record.days.length} completed days.` };
    render();
  }

  // ---- the rest ----------------------------------------------------------------------------
  function download() {
    const record = sync.current();
    const blob = new Blob([JSON.stringify(record, null, 1)], { type: "application/json" });
    const a = el("a", { href: URL.createObjectURL(blob), download: `rambam-record-${new Date().toISOString().slice(0, 10)}.json` });
    document.body.append(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 10000);
  }

  async function signOutOthers() {
    if (!confirm("Sign out every other device signed in to this account? They keep working, as guests, until you sign in on them again.")) return;
    try {
      const ended = await sync.signOutOthers();
      viewState = { message: ended ? `Signed out ${ended} other device${ended === 1 ? "" : "s"}.` : "No other devices were signed in." };
    } catch {
      viewState = { message: "Couldn't reach the server. Try again when you're online." };
    }
    render();
  }

  async function signOut() {
    const s = sync.status();
    const warn = s.pending ? " Changes on this device that haven't synced yet will be lost." : "";
    if (!confirm(`Sign out on this device? Your Record stays saved for when you sign in again.${warn}`)) return;
    await sync.signOut();
    panel.hidden = true;
  }

  page.button.addEventListener("click", () => {
    panel.hidden = !panel.hidden;
    if (!panel.hidden) { view = "main"; viewState = {}; render(); }
  });

  document.addEventListener("visibilitychange", () => { if (!document.hidden) sync.refresh(); });
  window.addEventListener("online", () => sync.refresh());
  return sync;
}
