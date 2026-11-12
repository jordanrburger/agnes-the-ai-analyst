### Added
- **Admins and agents can see the data disk and the tables waiting for it.** `GET /api/health/detailed` gains `services.disk` (free and total bytes, the disk floor, how many tables wait, status `warning` below twice the floor or while a table waits and `error` below the floor), shown by `agnes diagnose` and `agnes diagnose system` with a suggested action. `agnes admin list-tables` prints "waiting for disk until <time>" (`last_sync_wait_until` in the registry), and `agnes admin jobs show` lists `result.waiting_for_disk` of a data refresh. The disk reading works with the `disk_guard` switch off.

### Changed
- The disk section of `agnes doctor` now grades free space against the disk floor (the larger of `floor_gib` and `floor_pct`, default 2 GiB or 10 %) instead of a fixed 5 %, so it agrees with the health check. It reads `error` below the floor and `warning` below twice the floor.
