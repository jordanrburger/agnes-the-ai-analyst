### Fixed
- **A job that finishes while the worker is shutting down is now counted in
  `agnes_job_duration_seconds` and `agnes_job_failures_total`.** The worker
  records a job's outcome metrics in the same thread that persists the outcome,
  so a cancellation landing between the database write and the metric no longer
  drops the observation.
