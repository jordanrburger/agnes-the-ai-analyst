### Fixed
- **Updating an MCP tool with an explicit `null` for a required field no longer
  answers 500.** `PUT /api/admin/mcp-tools/{tool_id}` with `null` for
  `original_name`, `exposed_name`, `mutating` or `enabled` now answers 422 on
  both app-state backends, where Postgres answered 500 and DuckDB a 409 that
  quoted the database error; `null` for `mode` answers 422 instead of a 400.
  A database constraint violation on `POST /api/admin/mcp-tools`,
  `PUT /api/admin/mcp-tools/{tool_id}` and
  `POST /api/admin/mcp-tools/{tool_id}/grants` answers 409 with a fixed code
  (`mcp_tool_conflict` for a tool, `mcp_tool_grant_conflict` for a grant) on both
  backends instead of a 500 or the raw database message.
