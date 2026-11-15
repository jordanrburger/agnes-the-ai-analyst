### Added
- **A read-only debug database role on every Postgres instance.** Migration `0555` creates the
  group role `agnes_debug_ro` (no login) and the schema `agnes_debug`: views over operational
  state such as SharePoint drive sync, jobs, extraction runs, sync state, connection counts and
  `pg_stat_activity`. The views carry no file names, document text, secrets or e-mail addresses:
  free-text errors are reduced to their exception class, cursors to a fingerprint. The role has
  no privilege on any table in `public`. Operators get a short-lived login with
  `python -m scripts.debug_access grant --name <who>` run in the app container; see
  `docs/runbooks/debug-database-access.md`. A database user without `CREATEROLE` skips the role
  and keeps the views.
