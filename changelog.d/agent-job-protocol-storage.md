### Internal
- Storage for durable agent jobs, not yet used by any producer: Postgres-only tables `agent_job_bindings`, `agent_turn_outcomes` and `agent_job_deliveries` (migration `0212_agent_job_protocol`) and the `agent_job_protocol_repo()` repository, whose create, dispatch, hand-off, renew, re-bind, outcome, finalize and resolve operations each run in one transaction fenced on the binding's generation.
- `jobs.defer()` requeues a claimed job and refunds its attempt on both app-state backends, and `reap_exhausted` no longer reaps jobs of kind `agent_run`.
- A new `agent-job-deliveries` worker kind, scheduled every minute on Postgres, delivers the outbox rows to owner webhooks and artifact-watch relays with backoff, and gives up on a row after eight attempts.
