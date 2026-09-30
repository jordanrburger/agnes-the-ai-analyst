### Fixed
- **Updating an MCP tool can no longer detach it from its source.**
  `PUT /api/admin/mcp-tools/{tool_id}` now rejects an empty, whitespace-only
  or `null` `source_id` with `422` instead of storing it. An empty value used
  to drop the tool from its source's listings and break every invocation, and
  `null` failed with a `500`. Omitting `source_id` keeps the current source,
  and a valid source id still moves the tool.
