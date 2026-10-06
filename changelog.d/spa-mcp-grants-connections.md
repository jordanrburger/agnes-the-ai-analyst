### Changed
- `/admin/mcp-tools/{tool_id}/grants` and `/connections/{source_id}` are now
  rendered by the React app. The tool grants page now shows the tool's real
  grant rows and, on a tool that can change data, a per-group "Can run
  mutating calls" opt-in. The server-rendered pages stay reachable at
  `/_legacy/admin/mcp-tools/{tool_id}/grants` and `/_legacy/connections/{source_id}`.
