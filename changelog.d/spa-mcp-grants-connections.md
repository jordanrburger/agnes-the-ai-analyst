### Changed
- `/admin/mcp-tools/{tool_id}/grants` and `/connections/{source_id}` are now
  rendered by the React app. On a tool that can change data, the grants page
  also offers a per-group "Can run mutating calls" opt-in. The server-rendered
  pages stay reachable at `/_legacy/admin/mcp-tools/{tool_id}/grants` and
  `/_legacy/connections/{source_id}`.
