### Fixed
- **A large snapshot or telemetry export no longer holds its whole response in API memory.**
  `POST /api/v2/scan` (behind `agnes snapshot create`, `agnes pull` auto-snapshots and
  `agnes query --remote --auto-snapshot`) and the parquet format of
  `GET /api/admin/telemetry/export` now write the response batch by batch to a temporary
  file under `AGNES_TEMP_DIR` and stream it from there. For local tables, BigQuery scans and
  the Postgres telemetry export, peak memory no longer grows with the result. Databricks
  scans, policied scans with delegated BigQuery credentials and the DuckDB-backed telemetry
  export still collect their result in memory before writing it. Scan responses keep the same
  bytes and headers. The parquet export now arrives in row groups of 50,000 rows and carries a
  `Content-Length`. A scan being sent takes temporary disk about the size of its body, which
  `api.scan.max_result_bytes` bounds only approximately.
