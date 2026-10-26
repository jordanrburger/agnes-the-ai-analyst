### Fixed
- **A table sample shows a DATE column as a date.** `GET /api/v2/sample/{table_id}`
  (behind `agnes sample`, `agnes describe`, the MCP tools `describe` and
  `sample`, and the catalog's sample preview) returned `2026-02-02T00:00:00` for a DATE value; it
  now returns `2026-02-02`. The sample also stops answering 500 for a table
  with a LIST or BLOB column, returns `null` instead of `NaT` for an empty
  date or time value, and labels a TIMESTAMP value as UTC (`+00:00`) like the
  rest of the API. `POST /api/mcp/query-table/{table_id}` renders DATE values
  the same way.
