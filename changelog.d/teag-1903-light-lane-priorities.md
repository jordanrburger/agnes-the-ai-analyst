### Fixed
- **Jobs a person is waiting for no longer queue behind session telemetry
  processing.** A reader's filtered run, a chat file conversion, an imported
  artifact's finishing step and call results are taken first, then refreshes,
  imports and workflow runs a person started, then scheduled maintenance.
  Session telemetry processing runs last, so on a busy instance the usage pages
  fall behind while the worker is busy instead of everyone else waiting.

### Added
- **Background job retention, behind the `jobs_retention` switch.** With it on,
  an hourly cleanup deletes finished jobs older than 30 days in small batches;
  change the window under Retention, Keep finished background jobs for (0 keeps
  them forever). Queued and running jobs and agent runs are kept.
- **A queue-wait metric.** `agnes_job_queue_wait_seconds` records, per worker
  lane and job kind, how long each job waited for a slot after it was due.
