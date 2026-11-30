### Fixed
- **Every workflow run now ends, and every send it made can be settled.** When a run fails between a send and
  its receipt (for example a tool answers with a character the database refuses), the send becomes "Not sure it
  was sent" and can be settled, instead of staying in flight. A send that certainly did not go out (the mail
  relay was unreachable or a connection was busy) is shown as "Not sent", tried again after 1, 5 and 15 minutes,
  and no longer counts toward pausing the workflow. A run blocked for longer than
  `workflows.blocked_run_max_minutes` (default 1440, 24 hours) fails with its reason, so its schedule starts again, and it is
  checked less often while it waits. A nested workflow step whose workflow was activated at another version fails
  instead of waiting. A run whose tick stops the worker three times in a row fails instead of being queued again
  forever. Connected-tool answers are capped at 512 KiB and step outputs at 1 MiB, without NUL characters.

### Added
- **Workflow metrics on `/metrics`:** open runs by state and the age of the oldest, unknown outcomes, the sweep's
  duration and a tick histogram (`agnes_workflow_*`), scraped into Datadog by the existing label.
