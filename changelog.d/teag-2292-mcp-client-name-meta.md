### Fixed
- **MCP tool calls from current clients now carry the client's name.** Clients
  on MCP protocol 2026-07-28, such as current Claude Code, send no `initialize`
  request and name themselves in each request instead, so their tool calls
  were recorded with no client in the audit log and in product events. Agnes
  now reads the client name from any MCP request, keeps `initialize` for older
  clients, and falls back to the user agent only when nothing better is
  known. The Telemetry page gains an **MCP clients** table with tool calls
  counted by client, also in the summary API (`mcp_clients`) and in
  `agnes admin telemetry mcp-clients`.
