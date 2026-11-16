### Changed
- **Report numbers from MCP tools load a little faster again.** When a
  refresh asks for several pages of one source at once, each page now opens
  its connection at the same time instead of waiting for the previous one to
  finish connecting. Behind `artifact_mcp_live_data`.
