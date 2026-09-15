### Fixed
- **A busy instance could starve its own upgrade indefinitely.** The
  auto-upgrade tick defers a pending recreate while a sync or `data-refresh`
  job is in flight — correct, since the recreate would kill that job — but
  the wait had no upper bound, so an instance whose refresh schedule
  overlaps most ticks never applied the pending image. Measured on a dev
  box: four consecutive deferrals, 19 minutes, for an image that had been
  built and pulled the whole time. `AGNES_UPGRADE_MAX_DEFER_SECONDS`
  (Terraform: `upgrade_max_defer_seconds` on `prod_instance` /
  `dev_instances`) now caps that wait — unset keeps the unbounded default,
  `0` never defers, and a positive value recreates once the pending drift
  has been held back that long. Every override is logged with how long the
  upgrade actually waited, so an interrupted sync is never silent.
  `upgrade_max_defer_seconds` now also rejects a non-numeric value at
  `terraform plan` time instead of silently falling back to an unbounded
  defer on the VM.
