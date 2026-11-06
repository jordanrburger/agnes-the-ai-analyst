### Fixed
- **MCP no longer offers `agent_duplicate` to callers it always refuses.**
  `tools/list` lists `agent_duplicate` only to a caller on an interactive
  session (a session JWT on the SSE transport `/api/mcp`), like the
  agent-template tools: its route `POST /api/v1/agents/{agent_id}/duplicate`
  needs an interactive session, and a PAT, an MCP connector token or a
  chat-session credential is refused with `interactive_session_required`.
  Duplicating an agent stays on the `/agents` page.
