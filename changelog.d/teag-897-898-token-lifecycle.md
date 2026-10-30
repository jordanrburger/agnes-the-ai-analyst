### Fixed
- **Revoking an MCP connector's sign-in now ends all of its access at once.**
  Revoking a refresh token or an access token at `POST /api/mcp/http/revoke`
  revokes every access and refresh token that client holds for your account,
  so a disconnected connector no longer keeps working on MCP and REST for up
  to 8 hours (TEAG-897, TEAG-712).
- **`agnes auth logout` after `agnes auth login --password` now ends the
  credential on the server.** The password login saves a 30-day personal
  access token instead of the session credential, which nothing could revoke,
  so logging out revokes it (TEAG-898).
