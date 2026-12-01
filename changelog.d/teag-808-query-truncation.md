### Fixed
- **Truncated SQL answers identify the cap that cut them.** REST returns the
  reason and value, and the CLI and MCP query tool explain how to return more.
  Admins can change the server row ceiling live with `query.max_rows`.
  Existing `AGNES_MAX_QUERY_ROWS` settings still work as a fallback.
