### Added
- **Agnes now notices when an AI tool connected over MCP reuses a refresh token it already exchanged.** The
  attempt was already refused; it is now also written to the audit log as `mcp_oauth.refresh_reuse`, and an admin
  can set `mcp.refresh_reuse_ends_grant: true` in the server config to disconnect that tool for that person when
  it happens, so a copied token cannot keep a connection alive. Off by default: tools that run several sessions on
  one sign-in can trip it in normal use. A retry within a minute of the exchange is never counted. Postgres-backed
  instances only.
