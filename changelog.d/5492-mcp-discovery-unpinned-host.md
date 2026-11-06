### Fixed
- **The MCP connector's own OAuth discovery documents named `http://localhost:8000` on an instance with no public URL pinned.** `/api/mcp/http/.well-known/oauth-authorization-server` and `/api/mcp/http/.well-known/oauth-protected-resource/api/mcp/http` now name the host the request arrived on, like the root discovery documents; a pinned public URL still wins.
