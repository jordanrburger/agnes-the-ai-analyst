### Fixed
- An MCP connector that leaves out `scope` when it asks for access now gets a
  token with the default `read` scope instead of one every MCP call refused
  with `403 insufficient_scope`, and the pre-registered `vscode-mcp` client
  can connect again: it was refused `invalid_scope` even when it asked for
  `read`.
