### Fixed
- **`mcp.tool_call` audit rows carry `params.client` on every Postgres instance**, as the 2026.43.0 notes say.
  The name the MCP client declares at `initialize` (the HTTP User-Agent as the fallback) was stored only while the
  `product_events` switch was on, so admins saw no client on the default setup. Product events themselves stay
  behind that switch; instances on the DuckDB app-state backend still record no client name.
