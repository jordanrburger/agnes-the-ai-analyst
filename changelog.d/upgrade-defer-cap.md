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
  defer on the VM. The clock is cleared both by a successful recreate and by
  any tick that finds no pending drift, so an upgrade that appears after a
  rollback starts its own wait instead of inheriting the previous one's.
  **The cap reaches an existing VM only when that VM is replaced:** the value
  is rendered into `metadata_startup_script`, and the instance's `lifecycle`
  block ignores changes to that attribute, so a running box keeps its current
  `/opt/agnes/.env` and its unbounded wait until it is recreated.
