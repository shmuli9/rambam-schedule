# CI deploys with a token limited to the rambam Worker

Pushes to `main` deploy through GitHub Actions. This differs from finances, in the same Cloudflare
account, which deploys only by hand from the laptop on the grounds that "anyone who can deploy can
steal the key".

The token stored in GitHub can update the rambam Worker and nothing else. Cloudflare has allowed
tokens limited to one Worker since September 2026, so this token can't deploy or delete finances.
Two things it can't do are done once, by hand, with the account-wide token kept in Bitwarden:

- creating the Worker;
- attaching `rambam.shteig.ing`.

After that, the CI configuration leaves the address out. Run in CI, Wrangler takes over an address
attached to another Worker without asking, and a token with domain rights could therefore move
finances' address.

We rejected Workers Builds, Cloudflare's own CI, because its token covers every Worker and every
domain's routes in the account, and its GitHub app gets write access to the repo.

**Accepted risk:** binding an R2 bucket needs no permission on that bucket, so even this token can
probably deploy a rambam Worker that reads or deletes finances' bucket. Reading gains an attacker
only ciphertext. Deletion is covered by finances' encrypted OneDrive export, which must be kept
current.

**If Phase 0 shows** the token can't upload the site's static files, deploys go back to manual from
the laptop. An account-wide token never goes into GitHub.

**Phase 0 results (2026-12-09):**
- **The token can deploy the site.** It uploaded all 294 static files and the Worker.
- **The address stays attached.** A deploy with no address in its config reports "No targets
  deployed", and `rambam.shteig.ing` keeps serving the new version.
- **The accepted risk is real.** The same token uploaded a Worker version that binds
  `finances-vault` (version `ca3c11d0`, never deployed). Keep finances' OneDrive export current.
