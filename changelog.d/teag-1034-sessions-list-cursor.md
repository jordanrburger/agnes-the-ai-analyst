### Fixed
- **The admin sessions listing can be read past 50,000 sessions.**
  `GET /api/admin/sessions/list` takes a `cursor` and returns `next_cursor`,
  which resumes after the previous page's last row, so a walk returns each
  session once while new ones arrive and keeps the first page's window.
  `next_offset` is now `null` once the next page would start past the
  50,000 offset cap instead of pointing at a `422`; the same holds for
  `GET /api/admin/telemetry/query`. `agnes admin sessions list --cursor`
  follows it. On Postgres a new index on `usage_session_summary
  (started_at, session_file)` serves the default sort. See
  `docs/api-reference.md`.

### Internal
- The boot repair for a database stamped at a renumbered migration id now
  runs each replayed revision with the Alembic configuration, so a revision
  that reads it (as `0435_ops_memory_cost_columns` does) no longer stops the
  app from starting.
