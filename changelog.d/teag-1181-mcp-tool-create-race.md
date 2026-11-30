### Fixed
- **Two admins registering an MCP tool under the same `tool_id` at the same
  moment no longer overwrite each other.** `POST /api/admin/mcp-tools` now
  writes with an insert that leaves an existing row alone, so exactly one
  request gets `201` and the other gets `409 tool_id_exists`; before, both got
  `201` and the second silently replaced the first tool. Updating a tool is
  unchanged.
