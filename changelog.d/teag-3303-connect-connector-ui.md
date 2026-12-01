### Fixed
- **On an instance with the connector UI off, `/connect` no longer recommends the claude.ai
  connector.** With `mcp.connector_ui_enabled` off, `/connect`, `/home` and the user docs hide
  only the Claude connector (claude.ai, Claude desktop) and ChatGPT, which reach Agnes from their
  vendor's cloud. Claude Code, Codex, Cursor, VS Code and the token setup on `/mcp-connect` stay.
  See [Connecting your AI tools](/documentation/connect-your-tools).
