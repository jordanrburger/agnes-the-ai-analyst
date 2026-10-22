### Fixed
- **A revoked MCP connector token now stops working on the REST API too.**
  After a connector (Claude Desktop, claude.ai, Cursor) access token was
  revoked at `/api/mcp/http/revoke`, the MCP endpoints refused it but REST
  routes such as `/api/me/profile` and `/api/query` kept accepting it until it
  expired, up to 8 hours later. Token resolution now checks the connector
  token's OAuth record, so a revoked, expired or unknown connector token
  answers 401 on REST as it already did on MCP (TEAG-564).
