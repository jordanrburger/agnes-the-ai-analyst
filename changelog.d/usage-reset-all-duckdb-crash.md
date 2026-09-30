### Fixed
- **`agnes admin telemetry reprocess` no longer crashes the DuckDB app-state
  backend once `usage_events` has grown to a few hundred thousand rows.** A
  single DELETE that (nearly) emptied a large `usage_events` table (6
  secondary indexes) crashed the process at the next CHECKPOINT; TRUNCATE
  crashed identically. `UsageRepository.reset_all` now drains `usage_events`
  in bounded batches, checkpointing after each, before clearing the smaller
  rollup tables and processor state in their existing single transaction — a
  crash mid-drain leaves events partially cleared rather than the whole
  scheduler state, and a retried reset repairs it. Postgres was never
  affected (a single DELETE over 1,000,000 rows costs ~1.3s there) and is
  unchanged.
