### Fixed
- **A per-reader report can no longer run the coordination backend out of
  memory.** Opening a `viewer`-mode report used to read every query's rows
  from the coordination backend (Redis) for each panel, so a dashboard of a
  dozen panels pulled the whole report once per panel at the same time and
  could get Redis killed, losing every key it held (chat replay, token and
  spend counters, rate limits). Each query's rows are now stored once, in its
  own result record, and a panel reads only its own; what one reader of one
  report keeps cached is capped by the new
  `artifacts.limits.max_viewer_cache_bytes_per_reader` (32 MiB by default,
  never below `max_result_bytes`, editable in `/admin/server-config`, 0
  disables), and a result that does not fit is refused on its panel instead
  of being written. An instance that has raised `max_result_bytes` or
  `max_rows_per_query` should raise this cap with them. When the coordination
  backend does not answer, the report's data requests answer
  `503 viewer_data_unavailable` instead of a server error. Readers recompute
  their data once after the upgrade.
