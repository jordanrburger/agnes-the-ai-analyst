### Fixed
- **MCP clients that send URL metadata can register again.** RFC 7591 dynamic
  client registration (`POST /api/mcp/{http,sse}/register`) returned an
  unhandled 500 whenever the client sent `client_uri`, `logo_uri`,
  `policy_uri`, `tos_uri` or `jwks_uri` — the registration dump kept those as
  pydantic URL objects, which the `oauth_clients` repositories could not
  serialize, so the failure landed before sign-in could even start. The dump
  is now taken in JSON mode, matching the coercion `redirect_uris` already
  had.
