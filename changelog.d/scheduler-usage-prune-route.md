### Fixed
- **The scheduler's daily `usage-prune` job now actually prunes `usage_events`.**
  It posted to `/api/admin/usage/prune`, a path no route serves (the endpoint is
  `POST /api/admin/telemetry/prune`), so every run got a `405` that was logged as a
  warning and dropped, and the retention window (`USAGE_EVENTS_RETENTION_DAYS` or
  `retention.usage_events_days`) was never applied from the scheduler.
  **Behavior change on upgrade:** on an instance that has set a usage-events
  retention window, the first scheduled run after this ships deletes every
  `usage_events` row older than that window, which is what the job was always
  meant to do. Instances with the window unset or `0` are unaffected: the handler
  short-circuits. On a very large backlog that first delete is slow (tens of
  seconds per million rows on the DuckDB app-state backend) and can outlast the
  scheduler's 60 s request timeout, which is then logged while the server finishes
  the work. To spread it out, lower `retention.usage_events_days` in steps.

### Internal
- New `tests/test_scheduler_job_routes.py` fails when a scheduler job row targets a
  path no route serves, including the optional rows that are only registered when a
  feature is on. Until now the scheduler tests pinned the literal path while the app
  tests used the real route, so nothing connected the two. Docstrings, the OpenAPI
  snapshot and the jobs table in `docs/jobs-classification.md` that still named
  `/api/admin/usage/*` now name the real `/api/admin/telemetry/*` routes.
