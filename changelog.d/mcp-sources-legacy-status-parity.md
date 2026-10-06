### Fixed

- `/admin/mcp-sources` no longer marks a token-authenticated MCP source "Needs auth" when its token comes from the server environment variable named in `auth_secret_env` rather than the vault. The source API reports this as a new `has_env_secret` flag (whether the variable is set, never its value).

### Internal

- The legacy twin of `/admin/mcp-sources` now shows the same connection status as the React page (Connected, Needs auth, Needs setup, Error, Disabled), and the React name cell stays on one line, so the structure gate compares the two pages row for row again.
