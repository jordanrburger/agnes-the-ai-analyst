### Added
- **An admin switch for the docker chat sandbox's foundation MCP tools**: `chat.foundation_mcp_enabled` in `/admin/server-config` (default on, no restart). Off, new docker chat sessions get no `agnes-foundation` MCP server and no `foundation_mcp` broker ticket, and `POST /api/broker/agnes-foundation` answers `404 foundation_mcp_disabled` for sessions already running. The stdio `agnes` MCP server is unaffected.

### Fixed
- **Saving only live switches in `/admin/server-config` no longer asks for a restart.** A section's restart verdict now comes only from a changed field that no live switch owns, so flipping `chat.broker_admin_reads` or `chat.foundation_mcp_enabled` reports `live`. `auth.microsoft.group_sync_enabled` is now classified as needing a restart, because its OAuth consent scope is read at startup.
