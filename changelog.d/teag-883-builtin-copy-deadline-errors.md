### Fixed
- **A query on a built-in table (`agnes_*`) now spends its timeout on building
  the per-request table copy too, and a database error while copying is a
  clean refusal.** The copy and the statement share one wall-clock budget on
  both app-state backends, and on Postgres the copy runs under a matching
  `statement_timeout`. A dropped connection or a failed read while copying
  answers 400 with an audit row instead of a 500. An admin query on the
  DuckDB backend no longer leaves a database cursor open. The refusal for a
  table with more than a million readable rows no longer tells the caller to
  add a `WHERE` clause, which could not change the outcome.
