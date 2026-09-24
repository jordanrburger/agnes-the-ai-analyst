### Added

- Agent schedules (`POST`/`PATCH /api/v1/agents/{slug}/schedules`) accept a `response_format` JSON Schema, the same structured-output request `POST /api/v1/agents/{slug}/responses` already supports, and a scheduled run's prompt gets the same JSON directive appended that the direct call adds. Postgres-only (A3 ratchet): a DuckDB-backed instance accepts the field on write but honestly reports it back as `null` rather than claim something was stored that wasn't.

### Fixed

- An unattended scheduled agent run had no way to carry state between two runs of the same schedule — every run started blind. Two bugs, fixed together: the run-due dispatcher hardcoded every enqueued job's `response_format` to `null` regardless of what the schedule itself requested, so a schedule could never ask for structured output at all; and even the direct, synchronous `POST /api/v1/agents/{slug}/responses` call — which already validates the answer against a requested schema — never persisted that validated result anywhere durable. A scheduled (or direct) run's validated structured answer now lands in `agent_runs.outcome_json`, readable back via `GET /api/v1/agents/{slug}/runs/{run_id}` by the schedule's next run. An answer that fails schema validation is never persisted as if it had succeeded.
