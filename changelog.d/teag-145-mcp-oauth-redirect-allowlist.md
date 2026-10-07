### Changed

- **BREAKING** MCP clients whose OAuth callback is neither on the redirect
  allowlist nor loopback are refused until an admin adds the callback to
  `mcp.oauth_redirect_uri_allowlist` in `/admin/server-config`. The built-in
  list supports Claude, VS Code, ChatGPT and Cursor; setting a custom list
  replaces it. Consent shows the destination and rechecks the live list
  before redirecting.
