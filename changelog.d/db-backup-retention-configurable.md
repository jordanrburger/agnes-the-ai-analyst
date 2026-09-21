### Changed

- **Daily-backup retention is an operator knob instead of a hard-coded 7.**
  `AGNES_DB_BACKUP_RETENTION_DAYS` in `/etc/agnes-watchdog.env` — the same file
  the webhook already lives in, and which the startup script preserves across
  reboots — sets how many dailies `agnes-db-backup.sh` keeps. The default is
  still 7, so no instance changes behaviour on upgrade.

  Seven was written for 8 GB dumps. A dump's size follows the database, and a
  schema migration can move it a long way in one night: adding a stored
  tsvector took one instance's dump from 8 GB to 28 GB, at which point seven
  of them no longer fit on the disk beside the database they came from. The
  first thing that breaks is not the disk — it is the canary restore, which
  needs scratch space on that same disk, so the verify starts failing while
  the dumps themselves keep being written. That instance went two days with
  backups nobody could prove were restorable.
