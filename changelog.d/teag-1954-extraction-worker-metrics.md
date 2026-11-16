### Added
- **Datadog now sees the extraction lane.** With the host agent on, the
  `extraction-worker` service is scraped like `app`: running jobs, job
  duration, queue wait and failures by job kind arrive as `agnes.jobs.running`,
  `agnes.job.duration_seconds`, `agnes.job.queue_wait_seconds` and
  `agnes.job.failures`, so a stuck crawl can be charted and alerted on.
