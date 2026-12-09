# Sign in with GitHub, handled by the Worker, not Cloudflare Access

Learners sign in with GitHub, and the Worker runs the OAuth flow itself:

1. It reads the learner's GitHub user id once, then throws away the GitHub token.
2. It gives the device its own sign-in cookie, which lasts until the device goes a year without use.

Anyone with a GitHub account can sign in and gets their own, empty record. If strangers ever became
a problem, a setting can limit sign-in to a list of GitHub usernames.

**Why:**
- **One system, all in the repo:** one GitHub OAuth app and about 60 lines of Worker code.
- **Easy for learners:** they sign in once per device and stay signed in.
- **Nothing to protect:** the data is which days of learning are done, so nothing here needs more
  security than that.

**The rejected first choice: Cloudflare Access.** finances already uses it, and the 2026-12-07
design chose it so we'd write no login code. We dropped it the next day, before anything was built:

- **Sessions too short:** an Access session lasts at most a month, so every device would sign in
  again monthly. Avoiding that meant our own device sign-ins on top of Access: two systems instead
  of one.
- **Settings out of sight:** Access's settings live in the Cloudflare dashboard, not in the repo.
- **Shared with finances:** it would use the same Zero Trust team as finances.
- **Trouble with installed apps:** it has known problems with home-screen apps.

**What we gave up:**
- **Edge blocking:** Access turned unsigned requests away before they reached the Worker.
- **Emailed one-time codes** for people without GitHub. "Sign in with Google" can be added behind the
  same identity module when someone needs it.
