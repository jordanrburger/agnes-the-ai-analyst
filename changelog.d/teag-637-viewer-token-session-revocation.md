### Fixed
- **Signing out, or revoking an MCP connector token, now also ends the data-app
  viewer tokens minted from it.** A viewer-mode data app's ten-minute data token,
  and the in-chat preview credential, now name the browser session or MCP
  connector token they were minted from and are refused as soon as that session
  is revoked (sign-out, password change, an admin's "revoke sessions") or the
  connector token is revoked or expires.
