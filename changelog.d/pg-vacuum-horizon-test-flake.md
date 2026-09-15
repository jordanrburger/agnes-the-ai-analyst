### Internal
- The PG vacuum-horizon regression probe no longer flakes. It read
  `n_dead_tup` after a single `VACUUM`, so an unrelated backend holding a
  snapshot for a moment failed the test and dequeued fully green PRs from the
  merge queue. It now re-vacuums for up to 10 s and, when it does fail, names
  the backends actually pinning the horizon. Bounded retrying cannot mask the
  regression it guards: the lease is held for the whole window, so a lease that
  pins the horizon still fails every attempt (verified against the pre-fix
  lease).
