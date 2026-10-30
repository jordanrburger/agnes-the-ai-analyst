### Fixed
- **Revoking an MCP connector's sign-in now ends all of its access at once.**
  Revoking a refresh token or an access token at `POST /api/mcp/http/revoke`
  revokes every access and refresh token that client holds for your account,
  so a disconnected connector no longer keeps working on MCP and REST for up
  to 8 hours (TEAG-897, TEAG-712).
- **`agnes auth logout` after `agnes auth login --password` now ends the
  credential on the server.** The password login saves a 30-day personal
  access token instead of the session credential, which logout could not
  revoke on its own, so logging out now revokes it. Creating further tokens
  from the CLI then points you to the web page, as after a browser sign-in
  (TEAG-898).
