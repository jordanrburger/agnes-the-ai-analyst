### Added

- **Activity**, a second tab on `/agents`: every schedule you own across every
  agent, with when it next runs, how its last run went, and — on opening a row
  — that schedule's recent runs with what each produced. Until now a scheduled
  agent disappeared the moment you created it: the only record of a run was a
  dispatch status that said whether Agnes queued a job, and the outcome sat
  unjoined across three tables.
- Pausing and resuming a schedule from that table, and a link into the run's
  own transcript.

### Changed

- The shared conversation row menu accepts a caller's own action list, so a row
  that is not a conversation gets the same popover, focus handling and
  outside-click rather than a second menu that drifts from it.

### Internal

- `app/services/agent_activity.py` is the one assembly behind both the page and
  `GET /api/v1/agent-schedules`.
- A failed run shows its error on the row and says **No transcript** instead of
  offering a link that goes nowhere — a run that fails never gets far enough to
  write a conversation, which is also why the chat list could never have been
  the home for this.
