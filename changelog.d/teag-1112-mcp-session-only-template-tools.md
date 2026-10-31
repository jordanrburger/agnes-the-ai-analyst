### Fixed
- **MCP no longer offers agent-template tools that would always fail.**
  `agent_save_template`, `agent_template_edit`,
  `agent_template_update_from_agent` and `agent_template_delete` call routes
  that need an interactive session, so `tools/list` now shows them only to a
  caller signed in with a session on the SSE transport (`/api/mcp`). A PAT, an
  MCP connector token or a chat credential, which those routes refuse with
  `interactive_session_required`, no longer sees them, and agent tool
  approvals no longer offer them.
