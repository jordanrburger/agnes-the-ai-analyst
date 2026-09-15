### Fixed
- **A non-admin MCP caller can now resolve an `agent_ask` background degrade.**
  When a run outlasts `timeout_s`, `POST /api/v1/agents/{slug}/responses` now
  includes `run_id` alongside `job_id` in the `202` body (Postgres app-state
  only — the `agent_runs` table is a PG-only record of the run). The MCP
  `agent_ask` tool's docstring now points a caller at `agent_run_get(slug,
  run_id)` to fetch the answer instead of the previously unreachable
  admin-only job lookup.
