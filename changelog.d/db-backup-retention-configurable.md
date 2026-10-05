### Changed

- **Daily-backup retention is an admin setting instead of a hard-coded sweep.**
  `retention.daily_backups_days` (editable in `/admin/server-config`, at
  least 1) sets how many nightly state backups the VM's `agnes-db-backup.sh`
  job keeps, the new one included — the `system.duckdb` copy and, on a
  Postgres side-car, the `pg_dump`. The job reads it on every run (state
  overlay first, then the static `config/instance.yaml`), so a save applies
  at the next backup with no restart. Old backups are now removed before
  the new dump rather than after it, so a lower limit frees space for that
  night's restore canary, and a sweep that fails alerts. The newest
  earlier backup is always kept until tonight's has passed its restore
  canary. The default is 8, the number the old `-mtime +7` sweep kept
  (today's plus seven older), so no instance changes behaviour on upgrade.

  A dump's size follows the database, and a schema migration can move it a
  long way in one night: adding a stored tsvector took one instance's dump
  from 8 GB to 28 GB, at which point seven of them no longer fit on the disk
  beside the database they came from. The first thing that breaks is the
  restore canary, which needs scratch space on that same disk, so the verify
  starts failing while the dumps themselves keep being written.
