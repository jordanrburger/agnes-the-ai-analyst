### Fixed
- **A job that finishes while the worker is shutting down is now counted in
  `agnes_job_duration_seconds` and `agnes_job_failures_total`.** When the
  worker is cancelled after a job's outcome has already been written to the
  database, it still records the outcome metrics instead of dropping them.
