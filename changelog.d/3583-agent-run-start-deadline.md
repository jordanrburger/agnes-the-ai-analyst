### Fixed
- **A queued agent run no longer starts hours after it was requested.** A
  background, scheduled or triggered run still waiting in the job queue when
  `agents.run_start_deadline_seconds` (default 900, `0` = no deadline) has
  passed since it was accepted is not started: no prompt is sent, checked
  right before the session is created and again right after, before a
  per-run Spending Mandate is bound. Its job fails with `start_deadline_passed` and the run
  closes `failed` under that code, so it shows on the owner's Schedules tab
  with a "Try again" step. The age counts from the job's creation, so a job
  put back in the queue keeps it. Waiting on a turn that is already running is
  not affected. The setting is editable in `/admin/server-config` and read on
  every run. (#3583)
