### Fixed
- **The scheduler's daily `usage-prune` job now actually prunes `usage_events`.**
  It posted to `/api/admin/usage/prune`, a path no route serves (the endpoint is
  `POST /api/admin/telemetry/prune`; an API rename missed the scheduler row), so every
  run got a `405` that was logged as a warning and dropped, and the retention window
  (`USAGE_EVENTS_RETENTION_DAYS` or `retention.usage_events_days`) was never applied
  from the scheduler.
  **Behavior change on upgrade:** on an instance that has set a retention window, the
  first scheduled run after this ships starts deleting every `usage_events` row older
  than that window, which is what the job was always meant to do. With the window unset
  or `0` nothing is deleted (the handler short-circuits), though each run records one
  `usage.prune` audit row.
  **Large backlogs:** on the DuckDB app-state backend one run deletes at most 50,000
  expired rows, oldest first, so a large backlog drains over several daily runs.
  `capped: true` in the response and the audit row says a run stopped at that limit
  and there may be more, and `agnes admin telemetry prune` says so. An instance on
  that backend that expires more than 50,000 rows a day should lower
  `SCHEDULER_USAGE_PRUNE_INTERVAL`. The bound exists because deleting all of a large
  `usage_events` table in one statement crashes DuckDB 1.5.2 at the next checkpoint
  (reproduced from about 175,000 rows). Postgres deletes every expired row in one
  call: about a second per million rows, holding about 150 MiB of memory per million
  while it counts.

### Internal
- New `tests/test_scheduler_job_routes.py` fails when a scheduler job row targets a
  path no route serves, including the optional rows that are only registered when a
  feature is on. Until now the scheduler tests pinned the literal path while the app
  tests used the real route, so nothing connected the two. Docstrings, the OpenAPI
  snapshot and the jobs table in `docs/jobs-classification.md` that still named
  `/api/admin/usage/*` now name the real `/api/admin/telemetry/*` routes.
