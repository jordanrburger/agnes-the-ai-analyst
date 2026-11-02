### Changed
- **`agnes admin telemetry export` reads `usage_events` once instead of twice,
  and a failed CSV or JSON read answers an error, never a short file.** Both
  formats are written to a temporary file under `AGNES_TEMP_DIR` before the
  response starts, which needs disk space for the export's size. On Postgres the
  file is fed from a cursor, so the result no longer sits in the server's memory;
  the DuckDB backend and Parquet still hold it in memory.
- **The `usage.export` audit row is written after the read,** with `result`
  `success`, `error.timeout` or `error`. An invalid `since` or `until` now leaves a row
  too.
- **New setting `telemetry.export_statement_timeout_s`** (default 300, editable
  in server config) bounds each statement of the export; a read over it answers
  504.
