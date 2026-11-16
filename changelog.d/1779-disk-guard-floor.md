### Added
- **Table syncs wait instead of filling the data disk.** With `features.disk_guard` on, a Keboola
  table sync or a materialized sync is held back while the data disk (and a separate scratch disk)
  has less free space than the disk floor, shown as waiting for disk, and retried by itself with
  the backoff from the `disk_guard` settings. The tables keep their data and other sources still
  sync. Off by default.
