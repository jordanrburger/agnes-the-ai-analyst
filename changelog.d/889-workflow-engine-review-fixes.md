### Changed
- **An instance workflow's job must not also run on its own schedule.** Granting
  a job whose `schedule` in the app's `agnes-config/jobs.json` is not `manual`
  is refused, and a job that gets its own schedule later stops the workflow
  with `job_has_schedule`, so the job never runs twice per slot.
- **Readiness checks an instance workflow's job grant.** Activation is refused
  until the job is granted, still declared by the app, has no schedule of its
  own and its service account is the granted, active one. A person's workflow
  can no longer declare `app.run_job` (`app_job_instance_only`).
- **A person's workflow waits at least 15 minutes with `after`.** Only an
  instance workflow may start sooner (down to `after 1m`). Wherever a time limit
  is required (`after` schedules, `app.run_job`), `budget.minutes` is at most
  10080 (7 days), so a run that hangs always releases the schedule.
- **Workflow expressions and checks may nest 32 parentheses deep**, up from six;
  a deeper one is refused with a message that names the limit.
- **`retention.workflow_runs_days` is at least 7.** A smaller number counts as
  7, and each workflow's newest successful run is never pruned.
- **Admins can settle an instance workflow run whose result is not known**, as
  the alert asks them to.
- **The approver cost cap applies to one model's answer.** The run's budget
  still reserves every model the route may try, so adding a fallback model no
  longer makes agent approval unavailable.

### Fixed
- **A passing database error no longer pauses an instance workflow.** A failed
  read before an app job starts, or while checking authority, blocks the step
  and retries on the next tick instead of pausing the schedule or leaving a job
  that never started as "result not known".
- **A pruned run can no longer take an unsettled action with it.** A run with an
  action that is still in flight or whose result is not known is kept until it
  is settled.
- **The daily prune of workflow runs stays fast on large instances.** One batch
  of 1,000 runs out of 200,000 took 53 seconds and now takes about one; the
  migration adds three indexes, and on a table over a million rows it skips
  them and logs the `CREATE INDEX CONCURRENTLY` statement to run off-peak.
- **Instance workflow alerts reach the alert webhook when the workflow is
  paused**, also during an outage that was already alerted. A run that succeeds after the pause no longer closes the alert
  of the still paused workflow, a failure of a run whose version was replaced no
  longer pauses the new version, and a job that reports its own failure is
  shown to admins even when it then exits 0.
- **An alert post the alert webhook does not take is no longer lost.** Every
  post of a newly reported service problem or instance workflow alert is kept in
  an outbox and the worker retries it every minute with backoff, for about two
  hours, with the same text; it is dropped when its problems were closed in the
  meantime.
- **A workflow's failure notice opens the workflow page** instead of the artifact page.
