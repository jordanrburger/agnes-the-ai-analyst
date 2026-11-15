### Fixed
- **Asking the chat how to connect an AI tool no longer gives every client the token-and-header setup.**
  For Claude Desktop, claude.ai and ChatGPT the chat now gives the connector URL ending in
  `/api/mcp/http`, the one shown on [Home](/home#connect), and says the client signs in with no
  token. The `/api/mcp/sse` endpoint with a bearer header from [Connect your editor](/mcp-connect)
  stays the setup for Claude Code, Cursor and VS Code. When a client's form asks for an OAuth
  Client ID and Client Secret, or the person names Gemini, the chat now says plainly that it cannot
  connect today, and why.
