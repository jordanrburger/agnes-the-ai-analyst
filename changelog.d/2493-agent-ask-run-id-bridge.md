### Fixed
- **A non-admin MCP caller can now follow an `agent_ask` background degrade to
  the run it started.** When a run outlasts `timeout_s`,
  `POST /api/v1/agents/{slug}/responses` now includes `run_id` alongside
  `job_id` in the `202` body (Postgres app-state only — the `agent_runs` table
  is a PG-only record of the run), so `agent_run_get(slug, run_id)` resolves the
  degrade's status, usage, cost and attention state. The answer itself comes
  from the owner-scoped `GET /api/v1/jobs/{job_id}` (MCP `agent_job_get`); the
  `agent_ask` docstring and `docs/api-reference.md` now say which of the two
  returns what, instead of pointing at the previously unreachable admin-only
  job lookup.
