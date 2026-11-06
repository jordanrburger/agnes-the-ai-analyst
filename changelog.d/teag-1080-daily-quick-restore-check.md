### Changed
- **The nightly Postgres restore check no longer restores the whole dump.** Each night the backup job
  reads the whole dump and restores everything except the rows of `corpus_chunks` into a scratch
  database. The complete restore now runs every Sunday at 19:00 UTC; a failed one alerts and fails the
  nightly job until a later restore passes. `backup.daily_schedule`, `backup.full_restore_schedule` and
  `backup.quick_check_skip_table_data` in `/admin/server-config` change the times, the interval and the
  skipped tables without a restart. Applies once an instance adopts the matching `customer-instance`
  module version. See `docs/DEPLOYMENT.md`.
