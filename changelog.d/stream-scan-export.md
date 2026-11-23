### Fixed
- **One large snapshot or telemetry export no longer runs an API process out of memory.**
  `POST /api/v2/scan` (behind `agnes snapshot create`, `agnes pull` auto-snapshots and
  `agnes query --remote --auto-snapshot`) and the parquet format of
  `GET /api/admin/telemetry/export` now write their result batch by batch to a temporary
  file under `AGNES_TEMP_DIR` and stream it from there, instead of holding the whole body in
  memory. The response bytes and headers are unchanged; a scan result can still take up to
  `api.scan.max_result_bytes` of temporary disk while it is sent.
