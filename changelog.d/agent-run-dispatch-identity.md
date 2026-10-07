### Fixed
- **A synchronous agent call no longer returns part of an answer.** When
  `POST /api/v1/agents/{slug}/responses` reached `timeout_s` while the answer
  was still being written, the partial text came back as a `200` and the run
  was closed while the turn continued. It is now a `202` with the job that
  keeps waiting on the same turn, and the run stays open until the turn ends.
- **An agent run whose conversation is deleted can no longer pay.** Deleting
  the session of a run that is still going records a stop on the run; its later
  purchases, and those of agents it delegated to, are refused with
  `run_cancelled`, and the run closes `cancelled` with `error_code:
  session_purged`. A permanent delete records the stop before it tears the
  sandbox down, and answers `503 run_fence_unavailable` (deleting nothing) if
  it cannot. A GDPR hard delete of a user (`DELETE /api/users/{id}?hard=true`)
  first stops every running agent run the user owns or started, revokes the
  Spending Mandates they fund, freezes their Spending Allowance and tears down
  their conversations; if any of that fails it answers `503` and deletes nothing.

### Changed
- **On Postgres every agent run is recorded before it starts.** API calls,
  schedules, inbound triggers and artifact watches write the run together with
  its job; if the run cannot be recorded nothing is queued and the API answers
  `503 run_record_unavailable`. Before the prompt is sent the run's session and
  turn are written to it once, and a run that cannot be bound is not sent
  (`run_record_missing`, `run_dispatch_refused`). Every payment signature checks
  the run under a row lock, which is what a later "cancel run" builds on.
