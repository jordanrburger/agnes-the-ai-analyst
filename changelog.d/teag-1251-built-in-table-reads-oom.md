### Fixed
- **Parallel reads of a large built-in table no longer restart the app.** On
  Postgres, three parallel `select count(*) from agnes_audit` over about 900,000
  rows exceeded the app container's 4 GiB limit and the kernel killed the process,
  ending every request in flight. A query over a built-in table now streams its
  rows in batches into a DuckDB copy limited by `query.internal_memory_limit_mb`
  (default 768) that spills to disk, and at most `query.internal_max_concurrent` copies (default 2) exist at once. Further
  queries wait up to `query.internal_queue_timeout_s` (default 60 s) and are then
  refused with `429` and `Retry-After`; beyond `query.internal_max_queued` waiting
  queries (default 8) they are refused at once.
