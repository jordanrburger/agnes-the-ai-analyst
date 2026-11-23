### Fixed
- **A large snapshot or telemetry export no longer holds its whole response in API memory.**
  `POST /api/v2/scan` (behind `agnes snapshot create`, `agnes pull` auto-snapshots and
  `agnes query --remote --auto-snapshot`) and the parquet format of
  `GET /api/admin/telemetry/export` now write the response batch by batch to a temporary
  file under `AGNES_TEMP_DIR` (compose: `/data/tmp`; unset: the platform temp directory) and
  stream it from there, so the API no longer builds the whole
  serialized response in memory (measured: a 1.3 GB scan body peaked at about 400 MB instead of
  1.6 GB, a 1 million row parquet export at about 230 MB instead of 1.8 GB). Databricks
  scans, policied scans with delegated BigQuery credentials and the DuckDB-backed telemetry
  export still collect their result in memory before writing it. A successful scan keeps
  the same body, status, `X-Agnes-*` headers, `Content-Length` and content type; when the
  temporary file cannot be created or written, the scan answers 500
  `temporary_storage_error` before any byte is sent. The parquet export
  now arrives in row groups of 2,000 rows (about 45% larger in the 1 million row measurement)
  and carries a
  `Content-Length`. A scan being sent takes temporary disk about the size of its body, which
  `api.scan.max_result_bytes` bounds only approximately; a parquet export briefly needs room
  for an Arrow staging copy plus the parquet file. Keep `AGNES_TEMP_DIR` on a disk-backed
  filesystem (on a memory-backed one these files count against the container's memory); to
  use a separate disk under compose, mount it into the API container and point
  `AGNES_TEMP_DIR` at its path inside the container.
