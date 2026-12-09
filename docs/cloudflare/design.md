# Rambam Yad on Cloudflare: sign-in and storage

**Status: agreed design, 2026-12-08. Not built yet.** Investigated on 2026-12-07 and settled over
six rounds of questions. Terms such as Learner, Guest and Record are defined in
[GLOSSARY.md](../../GLOSSARY.md). The decisions with lasting consequences have ADRs:

- [0001: Sign in with GitHub, handled by the Worker, not Cloudflare Access](../adr/0001-sign-in-with-github.md)
- [0002: R2, not KV, for learners' data](../adr/0002-r2-not-kv-for-learner-data.md)
- [0003: CI deploys with a token limited to the rambam Worker](../adr/0003-ci-deploys-with-a-worker-scoped-token.md)

## Summary

- **Hosting moves to Cloudflare,** at `rambam.shteig.ing`. One Worker serves the static site and a
  small `/api`, the same arrangement as `finances.shteig.ing`. Static files are free and unlimited.
- **Sign in with GitHub, handled by the Worker.** You sign in once per device and stay signed in
  until that device goes a year without use. Bitwarden fills in the GitHub login. Anyone with a
  GitHub account can sign in. The schedule stays public, and a **Guest** can use it without signing
  in.
- **Each Learner has a Record:** their schedule settings and completed days, kept as one JSON
  document in **R2**. Saves use compare-and-swap, so a stale device can't overwrite a newer copy.
  KV was ruled out because it can serve stale data and has no compare-and-swap.
- **Backups:** a daily backup of the whole Record, kept for 90 days. Restoring a date brings back
  both completed days and schedule settings.
- **One schedule page.** The faster-pace page goes, because effort per day is part of each Learner's
  schedule settings.
- **Migration:** sign in at the new address and use **"Import from my old gist"**: the page reads
  the old app's progress from the gist, read-only and without a token. The old address's "moved"
  page then only points to the new address and removes the old offline copy. The gist is never
  changed.
- **Deploys:** GitHub Actions deploys every push to `main`, using a token that can update only the
  rambam Worker. See ADR 0003.
- **Cost: $0.**
- **Adding a Learner:** send them the link.

## 1. Where things stand today

- **Hosting:** GitHub Pages serves the repo root at <https://shmuli9.github.io/rambam-schedule/>.
  `generate_schedule.py` writes two interactive pages, standard pace (effort 788) and faster pace
  (effort 1000). Each is one self-contained HTML file with its JavaScript inline. `sw.js` precaches
  the app and caches the texts as they are used.
- **State:** everything lives in `localStorage` on each device, shared by both pages:

  | Key | Holds | Synced today |
  |---|---|---|
  | `rambam-yad-progress-v1` | completed days `{n, t, days: [{iso, items: [[perek, from, to], …]}]}` | yes |
  | `rambam-yad-prefs-v1` | schedule settings: effort per day, start date, difficulty set | no |
  | `rambam-yad-view-v1` | reading-pane toggles (He, En, Notes, Steinsaltz, Diagrams) | no |
  | `rambam-yad-sync-v1` | GitHub token, gist id, last-change time | no |

- **Sync:** the code is in `generate_schedule.py`, in the block after `/* ---- cross-device sync`.
  Each device holds a **classic GitHub token with `gist` scope** and reads and writes
  `rambam-progress.json` in a secret gist. The **newest change wins**, judged by each device's own
  clock. It keeps 14 daily snapshots.
- **Weak points this design fixes:**
  - **The token is too powerful.** It can write every gist in the account.
  - **The gist is only unlisted.** Anyone with its URL can read it.
  - **Device clocks decide.** A slow or offline device can replace another device's whole list.
  - **Schedule settings aren't synced**, so the phone and the laptop can show different future days.
  - **Saved progress is silently ignored** when the perek list changes.

## 2. Requirements

| # | Requirement |
|---|---|
| R1 | Simple sign-in: once per device, then stay signed in |
| R2 | A login that lives in Bitwarden |
| R3 | Several devices: the installed app on the iPhone, and any browser |
| R4 | Data in Cloudflare's free storage instead of gists |
| R5 | Good architecture: scalable, understandable, modular, cheap |
| R6 | Never lose existing data; a clear migration path |
| R7 | Only you for now, but adding Learners should be easy, each with their own schedule and completed days |
| R8 | As simple as possible. Security matters little: the data is which days of learning are done |

## 3. Findings

### 3.1 Sign-in options

| Option | Signing in | Stays signed in | Other people | Verdict |
|---|---|---|---|---|
| **A. Sign in with GitHub, done by the Worker** | GitHub login, which Bitwarden fills in | as long as we like: a year without use | need a GitHub account | **Chosen** (ADR 0001) |
| B. Cloudflare Access (as finances) | GitHub or an emailed code | at most a month, unless we add our own device sign-ins on top | emailed code works for anyone | Rejected: two systems, settings in the dashboard, shared with finances, quirks with installed apps |
| C. Own username and password (as listoff) | a password for this app | as long as we like | you create accounts and reset passwords | More code, and passwords to manage |
| D. Sign in with Google | Google login | as long as we like | almost everyone has one | Later, behind the same seam, when someone needs it |

- **GitHub OAuth asks for no permissions,** so GitHub's consent screen offers only public profile
  information. The Worker reads the GitHub user id and username once, then discards the token.
- **Workers Free has 10 ms of CPU per request.** The OAuth exchange is just two `fetch` calls to
  GitHub, which count as waiting time, not CPU.

### 3.2 Storage options

| | **R2** | KV | D1 (SQLite) | Durable Objects |
|---|---|---|---|---|
| Consistency | strong | eventual: stale for 60 s or more | strong | strong |
| Compare-and-swap | yes: `onlyIf: {etagMatches}` | **no** | yes | yes |
| Free tier | 10 GB, 1M writes + 10M reads a month | 1,000 writes and 100k reads a day | 5M rows read + 100k written a day | free with SQLite storage |
| Fits this data? | **yes**: one small document per Learner | size yes, consistency no | yes, but needs a schema for one document | only needed for live push |

- **Data size:** about 60 KB per Learner by the end of a full cycle.
- **Decision: R2** (ADR 0002). finances already proved compare-and-swap on real R2.

### 3.3 Hosting

- **Workers with static assets.** The site is about 300 files and 40 MB. The limits are 20,000
  files and 25 MiB per file.
- **Only `/api/*` runs the Worker** (`run_worker_first = ["/api/*"]`). That counts against the free
  plan's 100,000 requests a day.
- **Page and API share one address,** so the sign-in cookie is a plain first-party cookie that
  Safari keeps.
- **`workers_dev = false` and `preview_urls = false`.**
- **`*.shteig.ing` is reachable from your iPhone:** its content filter already allows it.

### 3.4 Pitfalls with the installed app

- **The service worker must bypass `/api/*`.** Its cached fallback for page loads would otherwise
  answer the sign-in redirects.
- **iOS gives a home-screen app its own cookie jar,** so you sign in *inside* the installed app.
- **Sign-in passes through github.com,** which is outside the app's address. Phase 0 checks that the
  installed iPhone app comes back signed in, and that Bitwarden fills the GitHub login there.

## 4. Architecture

```
 iPhone home-screen app / any browser
 ┌──────────────────────────────────────────────┐
 │ schedule page (generated by Python)          │
 │   owns the schedule; the device copy lives   │
 │   in localStorage, so it works offline       │
 │ app/sync.js · api.js · record.js · device.js │
 │ app/account.js (account menu)                │
 └────────┼─────────────────────────────────────┘
          │ same origin: rambam.shteig.ing
          ▼
 ┌─ Cloudflare ────────────────────────────────────┐
 │ static assets (public, free)    /api/*           │
 │                                   ▼              │
 │ Worker: index.js (router)                        │
 │   auth/github.js    sign-in with GitHub          │
 │   auth/sessions.js  device sign-ins (cookie)     │
 │   auth/identity.js  request → learnerId          │
 │   learners.js       GitHub id → learnerId        │
 │   record-store.js   CAS + daily backups          │
 │                                   ▼              │
 │ R2 bucket "rambam-data" (private)                │
 └──────────────────────────────────────────────────┘
          ▲ OAuth (sign-in only)
       github.com
```

### 4.1 Repository layout

```
app/                       client modules: plain ES modules, no build step, tested with node --test
  api.js                   fetch wrapper: same-origin, X-Requested-With, timeouts; 401 → SignedOut, 412 → Conflict
  record.js                Record shape, validation, the conflict rule; pure, shared with the Worker
  device.js                the device's storage: guest data, the signed-in Learner's copy
  sync.js                  when to sync, compare-and-swap, retries, status
  account.js               the account menu, and the glue between the page and sync.js
worker/
  wrangler.toml            assets, run_worker_first ["/api/*"], R2 binding; no routes (the address is attached by hand, ADR 0003)
  src/index.js             router only
  src/auth/github.js       the OAuth flow: start, callback
  src/auth/sessions.js     create, check, refresh and end device sign-ins
  src/auth/identity.js     request → {learnerId}; the only file the rest of the Worker asks
  src/learners.js          GitHub id → learnerId; creates the Learner on first sign-in
  src/record-store.js      get/put with compare-and-swap, daily backups, backup list
  src/headers.js           no-store, nosniff and so on
  test/                    unit tests, plus wrangler dev --local with a fake GitHub
scripts/build-site.mjs     copies the deployable files into worker/public (gitignored); Node, not Python
scripts/remove-learner.mjs the admin command: ends a Learner's device sign-ins and deletes their data
scripts/deploy.ps1         first deploy and manual fallback only
.github/workflows/deploy.yml   tests, then deploy, on push to main
gh-pages branch            the old address: the "moved" page and a service worker that removes itself
```

The schedule code stays in `generate_schedule.py` for now. Its gist block, about 90 lines, is
replaced by `import('../app/account.js')` and two hooks:

- the page calls `store.changed(record)` after any change: a tick, an untick, starting over, or a
  schedule setting;
- `account.js` calls the page's `show(record)` to put a Record on screen: at start, and when
  another device's change arrives.

Opened from a file (where modules can't load), the page keeps the guest's data in the browser as
before, with no account menu.

### 4.2 Who owns what

- **The schedule page** owns the schedule and how it is drawn. It never sees a 401, an ETag or a retry.
- **`app/sync.js`** owns all the networking.
- **`app/record.js`** owns what a valid Record is and the conflict rule. Both modules are pure
  enough to run under `node --test`.
- **The Worker** knows nothing about schedules beyond checking that a Record has the right shape.

### 4.3 The two seams

| Seam | Today | Could become | What changes |
|---|---|---|---|
| `auth/identity.js` and `auth/*` | GitHub sign-in + device cookie | add Google (`auth/google.js`) | a new provider file and a second index in `learners.js` |
| `record-store.js` | R2 | D1, or a Durable Object per Learner | this file |

## 5. API

Everything is under `/api/v1/`. Calls from the page carry `X-Requested-With: XMLHttpRequest`, and
writes also need a same-origin `Origin`. Responses carry `Cache-Control: no-store`.

| Request | Responses |
|---|---|
| `GET /api/v1/auth/github?next=/output/…` | Sets a short-lived `state` cookie and 302s to GitHub's authorize page (no scopes) |
| `GET /api/v1/auth/github/callback` | Checks `state` and exchanges the code. Reads the GitHub user id and login, then discards the token. Finds or creates the Learner, sets the device sign-in cookie, and 302s to `next` (same-origin paths only) |
| `GET /api/v1/me` | 200 `{learnerId, login, hasRecord}`. 401 if not signed in |
| `POST /api/v1/signout` | Ends this device's sign-in and clears the cookie |
| `POST /api/v1/signout-others` | Ends every other device's sign-in for this Learner |
| `GET /api/v1/record` | 200 the Record + `ETag`. 304 with `If-None-Match`. 404 if none yet |
| `PUT /api/v1/record` | Needs `If-Match: <version>` or `If-None-Match: *`, otherwise 428. 200 `{version}`. **412 `{version, record}`** with the current copy. 400 invalid. 413 over 256 KiB |
| `GET /api/v1/backups` | 200 `[{date, completedDays}]`, newest first |
| `GET /api/v1/backups/:date` | 200 that day's Record. Restoring it is a normal `PUT` |

- **Download my data** happens in the browser. It saves the device's copy of the Record as a JSON
  file.
- **ETags** have `W/` and quotes stripped before they go to R2, because Cloudflare weakens ETags on
  gzipped responses (finances spike 4).

## 6. Data model and R2 layout

```jsonc
// A Record. Its version is the R2 ETag; device clocks play no part.
{
  "v": 1,                  // Record format
  "n": 1022,               // number of perakim the completed days refer to
  "settings": { "start": "2026-10-12", "effort": 788, "wset": "hand" },
  "days": [ { "iso": "2026-10-12", "items": [[0, 1, 12]] } ]
}
```

```
learners/<learnerId>/profile.json             {learnerId, github: {id, login}, createdAt}
learners/<learnerId>/record.json
learners/<learnerId>/sessions/<sha256(token)> {created, lastUsed}
index/github/<githubUserId>                   learnerId (create-only, so two first sign-ins can't race)
backups/<learnerId>/2026-12-07.json           the Record as it stood at the end of that day; deleted after 90 days by a lifecycle rule
```

- **The device sign-in cookie** is `<learnerId>.<random token>`. It is `HttpOnly`, `Secure` and
  `SameSite=Lax`, with `Path=/api`, so page scripts can't read it.
  - **Storage:** R2 stores only the token's hash.
  - **Expiry:** a sign-in ends after 365 days without use. `lastUsed` and the cookie are refreshed
    at most once a day.
  - **Signing out other devices** deletes the other entries under `sessions/`.
- **Learner ids are random,** not GitHub ids. A Google account can then be linked to the same
  Learner later, by adding an index entry.
- **Backups:** every successful `PUT` also writes that day's backup, so each backup is the day's
  final state.
- **Reading-pane toggles** stay on each device and aren't part of the Record.
- **A Record the page doesn't understand,** with a newer `v` or a different `n`, is neither loaded
  nor overwritten. The page says "Update the app" or "Your Record needs converting". The Worker also
  rejects malformed or oversized Records.

## 7. Devices, Guests and Learners

Each device stores data under separate keys for the **Guest** and for the **signed-in Learner**.

| Situation | What happens |
|---|---|
| Never signed in | The device is a Guest. Ticks and schedule settings stay on the device. |
| First sign-in, the Record is empty, the device has guest data | Ask: "Move N completed days into your Record?" Yes moves the completed days **and** that device's schedule settings. |
| First sign-in, the Record is empty, no guest data | Create the Record with start = the first learning day on or after today, effort 788 and the hand weights. The calendar data reaches start dates up to 12 Feb 2030. |
| First sign-in on this device, the Record isn't empty | The Record wins. Guest data stays on the device under its own keys. |
| The sign-in ends (a year without use, or "Sign out all other devices" on another device) | Keep working as that Learner. Changes wait, and are sent only when **the same** Learner signs in again. |
| A different Learner then signs in on that device | The first Learner's unsent changes are never sent into the second Learner's Record. The device warns that they'll be discarded. |
| Sign out | That Learner's data is wiped from the device. Guest data, if any, comes back. |

## 8. Sync protocol

The device keeps its own copy, plus the **base**: the version and content it last synced.

- **When it syncs:**
  - a couple of seconds after the last change;
  - when the app opens;
  - when the app comes back on screen.

  Nothing runs on a timer. Offline, changes wait and go out once the device is back online.
- **Status** shows in the account menu: "Synced 2 min ago", "Offline, will sync" or "Sign in to sync".

1. **Pull.** `GET` with `If-None-Match: <base version>`. A 304 means nothing changed. If the device
   has no unsent changes, it adopts the new Record and the page rebuilds. **A device that changed
   nothing always takes the Record**, so a phone that was offline can't undo an untick made on the
   laptop.
2. **Push.** If the device copy differs from the base, `PUT` with `If-Match: <base version>`. On 200,
   the device copy becomes the new base.
3. **On 412**, another device saved first, and the response carries the Record.
   - **Both devices only ticked forward:** neither shortened the completed days from the base, and
     neither changed the schedule settings. Then one run of completed days contains the other. Keep
     the longer one, and push it if it's ours.
   - **Anything else** (an untick, starting over, a restore, or schedule settings changed on both):
     **the Record wins**. The device shows "Another device changed your schedule; the change on this
     device wasn't saved." Backups can still undo it.

`app/record.js` holds this rule as pure functions, tested with `node --test`.

## 9. Account menu, page and Learners

- **The account menu** replaces the Sync and Restore buttons. It holds:
  - **"Sign in with GitHub"**, or your GitHub username once signed in;
  - **sync status**;
  - **Restore a backup:** pick a date. This brings back completed days and schedule settings;
  - **Import from my old gist**, while the Record has no completed days (section 10; removed in
    Phase 4);
  - **Download my data**;
  - **Sign out all other devices**;
  - **Sign out**.

  Schedule settings stay where they are on the page.
- **"Forget all completed days"** stays. Its confirmation now says it affects all your devices. To
  undo it, restore yesterday's backup.
- **One schedule page.** `rambam_schedule_b1000.html` redirects to `rambam_schedule.html`, and the
  manifest's "Faster pace" shortcut goes. The fixed-pace XLSX, PDF and ICS downloads stay.
- **The landing page stays,** trimmed to the one schedule, "How it works" and the downloads.
- **Calendar:** Diaspora (UK) for everyone. Israel can become a schedule setting later.
- **Adding a Learner:** anyone with a GitHub account signs in and gets their own empty Record, so
  you just send them the link. If strangers ever became a problem, an `ALLOWED_GITHUB_USERS` setting
  limits sign-in to a list.
- **Removing a Learner:** run `scripts/remove-learner.mjs <github-login>`. It ends their device
  sign-ins and deletes their Record and backups. While sign-in is open to anyone, they could come
  back with a fresh, empty Record.
- **Out of scope:** "Sign in with Google" (until someone needs it), and starting a second cycle after
  finishing the whole Rambam.

## 10. Migration path

The new address is a different origin, so it can't read what the old address saved on each device.
The old app's progress is in the gist, though, and a secret gist can be read by anyone with its
link, without a token.

1. **Build and test the new address with no real data:** run the Phase 0 checks, then use a test
   Learner. Meanwhile the old address keeps working with gist sync. GitHub Pages now publishes a
   `gh-pages` branch, pinned to the old app, so `main` only feeds Cloudflare.
2. **Switch in one go:**
   1. On the old app, check the last day you ticked has synced ("✓ Synced").
   2. Open `rambam.shteig.ing`, sign in with GitHub, and set **Effort/day** and **Difficulty** to
      your usual pace (the gist holds only completed days, not settings).
   3. In the account menu, **Import from my old gist**: paste the gist's link. The page shows "N
      completed days, first – last", and moves them into the Record. The start date is the first
      completed day.
   4. **Check:** the number of completed days, the finish date and the next day's learning match the
      old app.
   5. Publish the **"moved" page** on the old address (the `gh-pages` branch): it points to the new
      address, and its service worker clears the old caches and unregisters. It carries no data.
3. **On the iPhone,** add `rambam.shteig.ing` to the home screen and delete the old icon. An
   installed app can't move to a new address.
4. **The gist is never modified or deleted.** The import only reads it.
5. **Clean-up (Phase 4):** remove the import (`app/gist.js`) once you've switched. Revoke the
   `gist`-scope token on GitHub.

Anyone else who used the public page and didn't sync to a gist starts again at the new address,
or keeps using the old one until the moved page goes up. Today that is no one.

## 11. Security

This is proportionate to the data: which days of learning are done.

- **Sign-in:**
  - **GitHub OAuth with no scopes.** A random `state` in a short-lived cookie guards the callback.
  - **The GitHub token is discarded** right after reading the user id.
  - **Secrets:** the OAuth client secret is a Worker secret, set once by hand. CI deploys never touch
    it.
- **Device sign-ins:**
  - **Cookie:** `HttpOnly`, `Secure`, `SameSite=Lax`.
  - **Tokens:** random 256-bit, stored hashed.
  - **Ending them:** they can be ended from the menu, or by the remove command.
- **Isolation:** every R2 key comes from the server's learnerId, never from anything the client
  sends.
- **CSRF:** the API requires `X-Requested-With`, and writes need a same-origin `Origin`.
- **No long-lived secrets in page storage.** The `gist`-scope token goes.
- **Local development:**
  - **What it does:** a switch skips GitHub and signs in as a test Learner.
  - **Where it works:** only when the request's address is localhost.
  - **It can never switch on in the deployed Worker.** finances does the same.
- **Not done, deliberately:**
  - Requests aren't blocked before they reach the Worker. An unsigned request just gets a 401.
  - Nothing is encrypted beyond what R2 and HTTPS give.
- **Deploys:** see ADR 0003, including the accepted risk that this Worker could be made to bind
  finances' bucket. Keep finances' OneDrive export current.

## 12. Cost

| Piece | Free allowance | One Learner |
|---|---|---|
| Static assets | unlimited | all page and text loads |
| Worker (`/api/*`) | 100,000 requests a day | under 200 a day |
| R2 storage | 10 GB-month | under 1 MB, including 90 days of backups |
| R2 writes | 1,000,000 a month | about 650 a month (Record, backup, daily sign-in refresh) |
| R2 reads | 10,000,000 a month | about 6,000 a month (each API call also reads the sign-in) |
| GitHub OAuth app | free | — |
| GitHub Actions | free on a public repo | a minute or two per push |

**Total: $0**, with room for hundreds of Learners.

## 13. Build plan

Each phase ends with a check.

- **Phase 0: setup and spikes.**
  - **Set up by hand:** create the Worker, attach `rambam.shteig.ing`, and register the GitHub OAuth
    app with callback `https://rambam.shteig.ing/api/v1/auth/github/callback`. Put its secret into
    the Worker. Deploy a stub with only the sign-in routes.
  - **Then check:**
    1. **Sign-in from the iPhone home-screen app:** you go out to github.com and come back to the
       installed app, signed in.
    2. **Bitwarden fills the GitHub login** inside the installed app.
    3. **The deploy token:** a token limited to the rambam Worker can upload the static files. If it
       can't, deploys stay manual (ADR 0003).
    4. **finances' bucket:** whether that token can bind finances' R2 bucket.
    5. **The address:** a deploy without the address in its config leaves the address attached.
  - **Results (2026-12-09): all passed.**
    - **Checks 1 and 2:** on the iPhone, the installed app opened GitHub in an in-app Safari view.
      Bitwarden offered the login, and the app came back signed in. It was still signed in after
      being closed and reopened.
    - **Checks 3 and 5:** passed (see ADR 0003).
    - **Check 4:** the risk is real (see ADR 0003).
    - **Device pairing isn't needed.**
  - **If check 1 fails:** add device pairing. A signed-in device shows a short code, and the iPhone
    app enters it to sign in.
- **Phase 1: Worker and R2.**
  - **Build:** create the bucket and its lifecycle rule. Write the Worker and its tests: the OAuth
    flow against a fake GitHub, device sign-ins, compare-and-swap races and rejected Records. Add
    the GitHub Actions deploy.
  - **Check:** CI goes green and the site serves from Cloudflare.
- **Phase 2: client.**
  - **Build:** `app/*.js`, with unit tests for the conflict rule, the device rules (section 7) and
    the first-settings rule. Merge the two schedule pages and add the account menu. Make `sw.js`
    precache `app/` and bypass `/api/*`. Trim the landing page. Add "Import from my old gist".
  - **Check:** two browsers racing ticks, an untick conflict, going offline and back, a sign-in
    ending, and signing out.
  - **Results (2026-12-09):** those cases run as tests of `app/sync.js` against the real Worker code
    (`worker/test/app-sync.test.js`). In Chrome against `wrangler dev`: guest ticks, first sign-in
    moving guest days in, ticks and pace changes reaching the Record, the backup list, "Forget all",
    and importing the real gist. The import gave 42 completed days, and the finish date and the next
    two days matched the old app on the iPhone.
- **Phase 3: switch** (section 10).
  - **Check:** the counts match, and the phone and the laptop show the same completed days and
    future days.
- **Phase 3 results (2026-12-09):** on the iPhone, the new home-screen app signed in and imported the
  gist: the counts, finish date and next days matched. The old address now serves the moved page
  from `gh-pages`, and forwards a browser tab to the same page at the new address.
- **Phase 4: clean-up.** Remove the gist sync code and revoke the token. Update the README: the new
  URL, deploys, adding and removing a Learner, restoring a backup.
  - **Done (2026-12-09):** the gist sync code went in Phase 2; the import (`app/gist.js`) and the
    Phase 0 test page are removed; the README is updated. **Left:** you revoke the `gist`-scope
    token on GitHub, and `scripts/remove-learner.mjs` waits until someone needs removing (it needs
    an R2 credential).

## 14. Risks

| Risk | Mitigation |
|---|---|
| The iOS home-screen app doesn't come back signed in from github.com | Phase 0 check 1. Fallback: device pairing by code |
| A future change to the perek list makes old completed days point at the wrong text | The page refuses such a Record instead of overwriting it (section 6). Converting it is separate work |
| Reading the gist fails (GitHub's limit of 60 unauthenticated requests an hour per network) | Try again later; the gist is untouched |
| A Learner without a GitHub account | Add "Sign in with Google" behind the same seam |
| Strangers sign in | Harmless at this scale. Turn on `ALLOWED_GITHUB_USERS` |
| A compromised GitHub account reaches finances' R2 bucket | Accepted in ADR 0003. finances stores only ciphertext. Keep its OneDrive export current |

## Sources

- GitHub: [authorizing OAuth apps](https://docs.github.com/en/apps/oauth-apps/building-oauth-apps/authorizing-oauth-apps) (web flow, `state`, scopes)
- Installed apps on iOS: [iOS standalone PWA login thread](https://developer.apple.com/forums/thread/649699)
- Storage: [KV limits](https://developers.cloudflare.com/kv/platform/limits), [how KV works](https://developers.cloudflare.com/kv/reference/how-kv-works/), [R2 pricing](https://developers.cloudflare.com/r2/pricing), [R2 Workers API](https://developers.cloudflare.com/r2/api/workers/workers-api-reference/), [D1 limits](https://developers.cloudflare.com/d1/platform/limits)
- Workers: [limits](https://developers.cloudflare.com/workers/platform/limits), [static assets billing](https://developers.cloudflare.com/workers/static-assets/billing-and-limitations)
- Cloudflare Access, the rejected option (session management, up to a month): [session management](https://developers.cloudflare.com/cloudflare-one/identity/users/session-management)
- Deploy-token scoping, researched 2026-12-07: per-Worker API token permissions (2026-09-15), Wrangler's custom-domain behaviour in CI, and the scope of Workers Builds. The conclusions are in ADR 0003.
- Your own prior art: `D:\code\finances\docs\cloudflare\` (decisions Q17, Q18; spike 4), and `D:\code\listoff\worker\worker.js`
