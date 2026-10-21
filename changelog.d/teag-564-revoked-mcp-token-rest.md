### Fixed
- **A revoked MCP connector token now stops working everywhere at once.** After
  a connector (Claude Desktop, claude.ai, Cursor) access token was revoked at
  `/api/mcp/http/revoke`, the MCP endpoints refused it but REST routes such as
  `/api/me/profile` and `/api/query` kept accepting it until it expired, up to
  8 hours later. Every surface now checks the token's OAuth record, so a
  revoked, expired or unknown connector token answers 401 on REST too (TEAG-564).
