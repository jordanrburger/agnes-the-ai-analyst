### Fixed
- **A Keboola sync that was killed by its timeout or the out-of-memory killer
  no longer breaks or fills the disk for the syncs after it.** The Keboola
  extractor now deletes a leftover `extract.duckdb.tmp.wal` before it builds a
  new extract, so it is no longer replayed into the next run's database. A
  `kbc-export-*` or `kbc-slice-*` scratch directory created by this release in
  the scratch root (`AGNES_TEMP_DIR`, `/data/tmp` on Docker deployments) is
  removed at the start of the next sync as soon as the process that owned it
  is gone, instead of only once it is older than `AGNES_SCRATCH_MAX_AGE_SEC`
  (one hour by default); one whose owner lock cannot
  be checked is kept and logged. Directories without an owner lock (DuckDB
  spill directories, and those left by an older release) are still removed
  only once they are older than that threshold.
