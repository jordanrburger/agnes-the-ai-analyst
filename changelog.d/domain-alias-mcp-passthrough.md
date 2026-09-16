### Changed
- MCP connectors (claude.ai, Claude Desktop, Claude Code, Cursor, VS Code, …)
  configured with an Agnes instance's previous hostname keep working after a
  domain move. The `DOMAIN_ALIAS` host now serves the MCP connector endpoint,
  its discovery documents, and the OAuth token endpoint directly; the browser
  `authorize` step still redirects to the canonical domain for sign-in, and
  every other path on the alias keeps showing the "this address has moved"
  notice (or redirecting), unchanged.
- The MCP OAuth server now enforces RFC 8707 resource indicators. With a pinned
  public origin (`AGNES_BASE_URL` / `SERVER_URL`, the norm in production)
  `/authorize` refuses a `resource` that does not name this instance — its
  canonical or `DOMAIN_ALIAS` origin at the connector path — and every bearer
  token is checked against the canonical resource, so a token issued for an
  unrelated resource is refused. Connectors that send no indicator, PATs, and
  tokens issued for the alias keep working; a token whose stored resource names
  a hostname that is neither the canonical host nor `DOMAIN_ALIAS` is refused
  and that client signs in once more. Without a pinned origin the app has no
  origin of its own to compare against, so only the connector path is checked.
