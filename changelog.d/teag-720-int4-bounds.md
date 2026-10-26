### Fixed
- **An integer too large for its database column answers a validation error
  instead of 500.** `PUT /api/chat/journey` refuses a `successful_answers`
  below 0 or above 2147483647 with 422 (a negative count was stored before).
  `PUT /api/artifacts/{artifact_id}/data-settings` refuses a
  `refresh_min_interval_s` above 2147483647 with 400 `invalid_content`, and
  the admin routes `POST /api/admin/mcp-tools` and
  `PUT /api/admin/mcp-tools/{tool_id}` refuse a `rate_limit_pm` below
  -2147483648 or above 2147483647 with 422. `POST /api/admin/register-table`
  and `PUT /api/admin/registry/{table_id}` refuse an `incremental_window_days`,
  `max_history_days` or `initial_load_chunk_days` outside the same range with
  422.
  `POST /api/admin/register-table/precheck`, which writes nothing, now refuses
  the same values with 422 as well, so a dry run agrees with the registration.
