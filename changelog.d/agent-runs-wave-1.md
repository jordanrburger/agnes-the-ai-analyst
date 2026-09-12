### Added
- **Agent runs are now recorded, whatever started them.** A new `agent_runs`
  table holds one row per agent execution — a schedule coming due, an inbound
  API call, or you pressing Run — opened at dispatch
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
- **A timed-out agent run is no longer recorded as a success, nor left
  in-progress forever.** An `agent_response` job bounds one wait leg, not the
  turn, so a `timed_out` result with no answer was filing a still-generating
  turn as succeeded with an empty answer. It is now recorded as failed with
  `wait_exhausted`, carrying the session id and the tokens already spent so
  the chat stays reachable — nothing enqueues another leg on its own, so a run
  parked in-progress here would have had no future writer at all.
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
- **A run whose job was claimed or finished before the two were bound no
  longer sticks at `queued`.** A job enqueue wakes an idle worker immediately,
  so a run could be claimed — or claimed and completed — in the window before
  its run row knew the job id, and the worker's own writes found nothing to
  update. Both dispatch paths now reconcile against the job's own state once
  the binding exists, covering both the running and the finished case.
- **A run whose binding failed is retired instead of haunting the list.** The
  job id is the only link the worker has back to the run, so swallowing a
  failed attach left a row that nothing — not the worker's close, not
  reconciliation — could ever reach again.
- **A failing cost lookup can no longer turn a finished answer into a 500.**
  Run cost was built as a keyword argument, which Python evaluates before
  entering the frame meant to swallow bookkeeping failures, so a transient
  `llm_usage` read error replaced a completed, already-charged response with an
  error and left its idempotency reservation unfulfilled. Pricing is now
  measured inside the guard and the run is simply recorded unpriced.
- **Deleting an agent no longer silently keeps its run history.** The cascade
  swallowed every failure, not just the one it was written for (`agent_runs` is
  Postgres-only, so a DuckDB-backed instance has nothing to delete) — a real
  delete failure left the run prompts orphaned under a deleted agent with
  nothing to surface the leak.
- **A run records the prompt its caller wrote.** A structured-output run was
  storing the model-effective input, so every such run's recorded prompt ended
  with the schema directive Agnes appends rather than matching the request.
- `agnes agent runs` / `agnes agent run` label their result origin, like every
  other read surface.

### Internal
- **The chat message-rate test no longer depends on what time it runs.** The
  limiter buckets by UTC hour, so a suite run that straddled an hour boundary
  put the test's 4th message in a fresh bucket and nothing was refused —
  failing `DID NOT RAISE` for a reason unrelated to the code under test. The
  window key is pinned for the test. (Found when it dequeued an unrelated PR
  from the merge queue; the fixed-window behaviour itself is correct and
  documented on `ChatManager._msg_window_key`.)
