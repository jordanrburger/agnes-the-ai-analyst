### Fixed
- **Revoking an already used Cowork setup token now revokes the access token baked into its bundle.**
  `DELETE /api/user/setup-tokens/{id}` answered 404 once the bundle's setup
  token had been exchanged, so the bundle's pre-baked 24-hour access token
  kept working. The route now accepts the caller's own setup token while it is
  unexpired, used or not, and revokes the bundle's baked access token. The
  90-day token created by the exchange is not revoked by this route; revoke it
  under `/auth/tokens` (TEAG-698).
- **A session-file download link created with an MCP connector token now stops working once that token is revoked or expires.**
  `POST /api/v1/sessions/{session_id}/files/link` called with a connector
  token (Claude Desktop, claude.ai) returned a link that kept serving the file
  for its whole lifetime after `POST /api/mcp/http/revoke`. Such a link now
  answers 404 as soon as the connector access token that created it is revoked
  or expires, as a link created with a personal access token already did
  (TEAG-699).
