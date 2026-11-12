### Added
- **Large Keboola tables in `local` mode sync in minutes.** With the new
  `keboola_export_full_refresh` setting on, a full refresh of a `local`
  Keboola table reads it through the Storage API parquet export that
  `materialized` tables use instead of the DuckDB Keboola extension (about
  4,000 rows a second, so tables over roughly 15 million rows never finished
  within the sync time limit); the extension is tried only when the export
  fails. Tables with row filters use the parquet export too instead of a CSV
  loaded into memory whole. With the setting on, a Keboola full-refresh table
  with a bucket and no `where_filters` registered without a query mode through the API,
  `agnes admin register-table` or MCP becomes `materialized`, as the Add data
  source wizard and the Register panel already send. Off by default.
- **Registering a large unfiltered Keboola full-refresh table in `local` mode
  warns.** Above
  `data_source.keboola.local_rows_warning_threshold` rows (default 5,000,000;
  0 turns it off) the REST response, `agnes admin register-table`, the
  Register panel on Tables, Add source and first-time setup say so and suggest
  `materialized`. With `keboola_export_full_refresh` on there is no warning,
  because such a table already syncs through the export.

### Fixed
- **Timestamp columns of Keboola tables read through the Storage API parquet
  export keep their timestamp type.** The export writes them as
  `Tue, 20 Oct 2026 08:40:01 Z`, which the retype could not parse, so such a
  column stayed text on `materialized` tables.
- **Registering a `materialized` Keboola table checks that the Storage table
  exists**, as `local` and `remote` registration already did, so a misspelled
  table is refused at registration instead of failing every sync.
- **The Register panel and the edit form on Tables name the Keboola modes by
  the path they use**: "Whole table (Storage API export)" is `materialized`,
  "Direct extract (extension)" is `local`. They were the wrong way round.
