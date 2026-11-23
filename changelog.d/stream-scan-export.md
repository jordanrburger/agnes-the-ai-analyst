### Fixed
- **One large snapshot or telemetry export no longer runs an API process out of memory.**
  `POST /api/v2/scan` (behind `agnes snapshot create`, `agnes pull` auto-snapshots and
  `agnes query --remote --auto-snapshot`) and the parquet format of
  `GET /api/admin/telemetry/export` now write their result batch by batch to a temporary
  file under `AGNES_TEMP_DIR` and stream it from there, instead of holding the whole body in
  memory. Scan responses keep the same bytes and headers. The parquet export now arrives in
  row groups of 50,000 rows and carries a `Content-Length`. While a scan is being sent it can
  take about `api.scan.max_result_bytes` of temporary disk; a Databricks scan still collects
  its result in memory before writing it.
