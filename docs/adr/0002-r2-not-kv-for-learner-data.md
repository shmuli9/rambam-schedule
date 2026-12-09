# R2, not KV, for learners' data

A learner's completed days and schedule settings are a few KB of JSON (about 60 KB at the end of a
full cycle), which is small enough for Workers KV. We store them in R2 anyway, because size wasn't
the deciding factor; consistency was:

- **KV can be stale.** Another location may keep serving the old value for 60 s or more after a write.
- **KV has no compare-and-swap.** A phone and a laptop syncing close together could therefore
  overwrite each other without either noticing.
- **R2 avoids both.** It is strongly consistent and supports conditional writes (`onlyIf:
  {etagMatches}`), so a stale save is rejected and retried instead of winning. finances proved
  this on real R2.

D1 would also work, but it adds a schema and migrations for what is one document per learner.
