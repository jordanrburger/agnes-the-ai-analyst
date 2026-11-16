### Added
- **Datadog now sees the extraction lane.** With the host agent on, the
  `extraction-worker` service is scraped like `app`: running jobs, job
  duration, queue wait and failures by job kind arrive as `agnes.jobs.running`,
  `agnes.job.duration_seconds.sum` and `.count`,
  `agnes.job.queue_wait_seconds.sum` and `.count`, and
  `agnes.job.failures.count`, so the lane's load, wait and failures can be
  charted and alerted on.
