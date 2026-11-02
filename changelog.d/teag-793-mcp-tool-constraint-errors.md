### Fixed
- **Updating an MCP tool with an explicit `null` for a required field no longer
  answers 500.** `PUT /api/admin/mcp-tools/{tool_id}` with `null` for
  `original_name`, `exposed_name`, `mutating` or `enabled` now answers 422 on
  both app-state backends, where Postgres answered 500 and DuckDB a 409 that
  quoted the database error. A database constraint violation on
  `POST /api/admin/mcp-tools`, `PUT /api/admin/mcp-tools/{tool_id}` and
  `POST /api/admin/mcp-tools/{tool_id}/grants` answers 409 with a fixed code
  (`tool_id_exists`, `mcp_tool_conflict`, `mcp_tool_grant_conflict`) on both
  backends instead of a 500 or the raw database message.
