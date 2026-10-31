### Fixed
- An MCP connector that leaves out `scope` when it asks for access now gets a
  token with the default `read` scope instead of one every MCP call refused
  with `403 insufficient_scope`.
