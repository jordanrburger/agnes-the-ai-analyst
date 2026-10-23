### Fixed
- **A job that finishes while the worker is shutting down is now counted in
  `agnes_job_duration_seconds` (and, for a failed handler,
  `agnes_job_failures_total`).** When the worker is cancelled while it is
  writing a job's outcome, it now records the metrics once that write returns
  within the shutdown drain, instead of dropping them.
