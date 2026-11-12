### Added
- **Large Keboola tables in `local` mode sync in minutes.** With the new
  `keboola_export_full_refresh` setting on, a full refresh of a `local`
  Keboola table reads it through the Storage API parquet export that
  `materialized` tables use instead of the DuckDB Keboola extension (about
  4,000 rows a second, so tables over roughly 15 million rows never finished
  within the sync time limit); the extension is tried only when the export
  fails. Tables with row filters use the parquet export too instead of a CSV
  loaded into memory whole. Off by default.
- **Registering a large Keboola table in `local` mode warns.** Above
  `data_source.keboola.local_rows_warning_threshold` rows (default 5,000,000;
  0 turns it off) the REST response, `agnes admin register-table` and the
  Register panel on Tables say so and suggest `materialized`.

### Changed
- **A Keboola table registered without a query mode is `materialized`** on
  the API and in `agnes admin register-table`, as the Add data source wizard
  and the Register panel already did, when it is a full refresh without
  `where_filters`; other Keboola tables stay `local`.

### Fixed
- **The Register panel and the edit form on Tables name the Keboola modes by
  the path they use**: "Whole table (Storage API export)" is `materialized`,
  "Direct extract (extension)" is `local`. They were the wrong way round.
