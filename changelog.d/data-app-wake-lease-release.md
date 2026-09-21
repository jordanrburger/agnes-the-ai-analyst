### Fixed
- A sleeping hosted data app woken by an inbound request (e.g. a browser
  visiting its holding page) could block a manual **stop**/**deploy** for
  up to `op_lease_ttl_s()` (several minutes) with `409 operation_in_progress`,
  even after the wake itself had long since finished — the ingress proxy's
  `_trigger_wake` held the shared `dataapp:op:{slug}` lease TTL-only and
  never released it early. The lease is now released as soon as the wake's
  own work actually completes, from inside the same threadpool worker that
  did the work (so the release always lands strictly after the wake's own
  success-state write, and survives the awaiting coroutine being cancelled
  on graceful shutdown), for both `sleep_mode="pause"` and the backgrounded
  `sleep_mode="recreate"` redeploy — so a stop/deploy right after a quick
  wake no longer has to wait out the full lease TTL.
