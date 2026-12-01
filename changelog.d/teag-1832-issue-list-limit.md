### Fixed
- **Issue report lists reject limits below 1.** The API returns HTTP 422,
  and the CLI commands report a usage error. MCP tools surface the same
  validation error when connected to an upgraded server.
