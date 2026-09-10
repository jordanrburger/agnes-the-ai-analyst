### Added
- **Agent runs are now recorded, whatever started them.** A new `agent_runs`
  table holds one row per agent execution — a schedule coming due, an inbound
  API call, another agent delegating, or you pressing Run — opened at dispatch
  (so a queued run is visible, not a gap) and closed with the outcome, the
  token counts and the USD cost. Read it with `agnes agent runs <slug>`,
  `agnes agent run <slug> <run-id>`, the `agent_runs`/`agent_run_get` MCP
  tools, or `GET /api/v1/agents/{slug}/runs`. Previously a scheduled run's
  only trace was `agent_schedules.last_status`, a dispatch status overwritten
  on every tick, while the actual outcome sat unjoined across the job row, the
  chat session and `llm_usage` — so "what did my agents do and how did it go"
  had nothing to answer from. Postgres-only; a DuckDB-backed instance answers
  a typed `501` and every write path degrades silently rather than letting
  bookkeeping break a run. Wave 1 of
  `docs/superpowers/specs/2026-09-09-agent-operations-surface-design.md`.
- **"Which of my agents need me" is one question now.** `agnes agent runs
  --attention` (MCP `agent_attention`, `GET /api/v1/agent-runs/attention`)
  lists unacknowledged runs that failed or asked their owner something, across
  every agent you own; `POST /api/v1/agents/{slug}/runs/{run_id}/acknowledge`
  clears one without rewriting what the run did.
- `scripts/backfill_agent_runs.py` reconstructs run history from existing
  `agent_response` job rows, so the new surfaces do not open empty on an
  instance that has been running agents for months. Idempotent, batched, with
  `--dry-run`; reconstructed rows are marked `backfilled` because per-run cost
  and true start time are not recoverable from a job row.
