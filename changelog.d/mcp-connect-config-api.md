### Added

- `GET /api/mcp-connect` returns the editor setup the `/mcp-connect` page shows: this instance's MCP endpoint URL and a ready-to-paste config per editor with a placeholder where the token goes. It never carries a token, and answers 404 when the MCP connector UI is switched off.
