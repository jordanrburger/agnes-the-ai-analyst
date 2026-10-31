### Fixed
- **MCP no longer offers agent-template tools that always fail.** `tools/list`
  stopped listing `agent_save_template`, `agent_template_edit`,
  `agent_template_update_from_agent` and `agent_template_delete`: their routes
  need an interactive session, and every MCP credential (PAT, connector token,
  chat-session credential) is refused with `interactive_session_required`.
  Saving, editing, refreshing and deleting a template stay on the `/agents`
  page and the signed-in CLI.
