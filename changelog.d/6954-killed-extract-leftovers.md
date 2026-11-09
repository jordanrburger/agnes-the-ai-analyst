### Fixed
- **A data sync that was killed by its timeout or the out-of-memory killer no
  longer breaks or fills the disk for the syncs after it.** The Keboola,
  BigQuery and MCP extractors now delete a leftover `extract.duckdb.tmp.wal`
  before they build a new extract, so it is no longer replayed into the next
  run's database. A `kbc-export-*` or `kbc-slice-*` scratch directory is
  removed at the start of the next sync as soon as the process that owned it
  is gone, instead of only once it is an hour old. A directory whose owner
  lock cannot be checked is kept and logged, so it never removes a live
  export.
