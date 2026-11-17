### Fixed
- **Microsoft 365 Copilot can finish signing in to the MCP connector.** A
  client that authenticates at the token endpoint with HTTP Basic and leaves
  `client_id` out of the form, as the OAuth standard allows, was refused with
  "Missing client_id" after a successful consent. The token and revocation
  endpoints now take the client id from the Basic header when the form omits
  it; the secret is still checked as before.
- **A refused MCP OAuth registration, token or revocation request is now
  logged** with its error and the client's user agent, so an admin can see
  which callback or credential a client was refused for. Add Microsoft 365
  Copilot's callback to `mcp.oauth_redirect_uri_allowlist`: see
  [Connect your tools](/documentation/connect-your-tools).
