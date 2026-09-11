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

### Fixed
- **Backfilled run history now includes successes.** `scripts/backfill_agent_runs.py`
  filtered on `jobs.status = 'completed'`, which only ever exists in the public
  job serialization — the table itself stores `done` — so a first run
  reconstructed failures and silently skipped every successful run.
- **A timed-out agent run is no longer recorded as a success.** An
  `agent_response` job bounds one wait leg, not the turn; a `timed_out` result
  with no answer now leaves the run `running` for the continuation leg to close,
  instead of filing a still-generating turn as succeeded with an empty answer.
- **A schema-validation failure keeps its session, tokens and cost.** That
  failure carries a finished, already-paid turn, and the run row was recording
  the most expensive run shape as the emptiest one.
- **Run cost is priced per call at the model that call used**, so editing an
  agent's model mid-flight no longer reprices a finished run at a rate it never
  ran on.
- **The largest page of runs can prove there is more behind it.** The page cap
  and the fetch cap were the same number, so a caller asking for the maximum
  always saw `has_more: false` with runs unreachable behind it.
- **A background run reports `running` while it runs**, rather than sitting at
  `queued` until it jumps to a terminal status.
- **A request refused before any work began no longer leaves a phantom run.**
  Chat disabled, the concurrency cap or a failed enqueue now close the
  provisional row as `cancelled` instead of leaving it `queued` forever.
- **A run started with a user PAT is recorded as `api`, not `manual`** — the
  classification now reads the verified token type rather than only detecting
  an agent PAT.
- **A run whose job finished before the two were bound no longer sticks at
  `queued`.** A job enqueue wakes an idle worker immediately, so a short run
  could be claimed and completed in the window before its run row knew the job
  id — the worker's close then found nothing to close. Both dispatch paths now
  reconcile against the job's own state once the binding exists.
- `agnes agent runs` / `agnes agent run` label their result origin, like every
  other read surface.
