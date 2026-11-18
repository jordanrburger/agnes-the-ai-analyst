### Fixed
- **A report, reply or file that fails to reach the support tracker for a
  moment is retried within minutes, not at the next `support.retry_interval`
  run.** A transient send failure now queues one extra `support-sync` run for
  when its backoff ends, or later if the answer carries `Retry-After`; the
  periodic run stays as the safety net. A `429` from the intake host is logged
  as a rate limit instead of hinting that `AGNES_SUPPORT_INTAKE_URL` is wrong.
