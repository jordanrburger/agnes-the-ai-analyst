### Changed
- MCP connectors (claude.ai, Claude Desktop, Claude Code, Cursor, VS Code, …)
  configured with an Agnes instance's previous hostname keep working after a
  domain move. The `DOMAIN_ALIAS` host now serves the MCP connector endpoint,
  its discovery documents, and the OAuth token endpoint directly; the browser
  `authorize` step still redirects to the canonical domain for sign-in, and
  every other path on the alias keeps showing the "this address has moved"
  notice (or redirecting), unchanged.
