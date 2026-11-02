### Changed
- **`agnes admin telemetry export` no longer loads a CSV or JSON result into the
  server's memory.** Rows go from a database cursor to a temporary file and then
  to the client with an exact `Content-Length`, and each export reads
  `usage_events` once instead of twice. A failed read answers an error, never a
  short file. Parquet still builds its file in memory.
- **The `usage.export` audit row is written after the read,** with `result`
  `success`, `timeout` or `error`.
- **New setting `telemetry.export_statement_timeout_s`** (default 300) bounds
  each statement of the export; a query over it answers 504.
