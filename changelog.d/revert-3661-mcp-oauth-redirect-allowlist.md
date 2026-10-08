### Internal

- Reverted the unreleased MCP OAuth redirect URI allowlist; MCP clients sign in exactly as in the last release.

### Fixed

- `/admin/server-config` no longer saves an empty list for a list setting whose value is explicitly null; it shows and keeps the default.
