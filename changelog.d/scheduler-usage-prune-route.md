### Fixed
- **The scheduler's daily `usage-prune` job now actually prunes `usage_events`.**
  It posted to `/api/admin/usage/prune`, a path no route serves (the endpoint is
  `POST /api/admin/telemetry/prune`; an API rename missed the scheduler row), so every
  run got a `405` that was logged as a warning and dropped, and the retention window
  (`USAGE_EVENTS_RETENTION_DAYS` or `retention.usage_events_days`) was never applied
  from the scheduler.
  **Behavior change on upgrade:** on an instance that has set a retention window, the
  first scheduled run after this ships deletes every `usage_events` row older than that
  window, which is what the job was always meant to do. With the window unset or `0`
  nothing is deleted (the handler short-circuits), though each run records one
  `usage.prune` audit row.
  **Large backlogs:** that first delete is not free. On Postgres it takes about a
  second per million rows and holds about 150 MiB of memory per million while it counts.
  On the DuckDB app-state backend it takes about 40 s per million rows, and from a couple
  of hundred thousand expired rows the process can crash at the next checkpoint
  (reproduced at 200,000). If you use that backend and have a window set, raise or
  clear it before upgrading, then lower it in steps toward the target.

### Internal
- New `tests/test_scheduler_job_routes.py` fails when a scheduler job row targets a
  path no route serves, including the optional rows that are only registered when a
  feature is on. Until now the scheduler tests pinned the literal path while the app
  tests used the real route, so nothing connected the two. Docstrings, the OpenAPI
  snapshot and the jobs table in `docs/jobs-classification.md` that still named
  `/api/admin/usage/*` now name the real `/api/admin/telemetry/*` routes.
