### Added
- **Artifacts: "Ask Agnes" per artifact.** An Editor turns the companion
  chat on for one artifact and may pin one of their own agents, whose
  instructions the companion adopts (the reader's own access always
  applies), on all four surfaces: the artifact detail page's new *Ask Agnes*
  panel (rendered only while the instance switch `artifacts.chat.enabled` is
  on; the agent picker lists the viewer's own agents plus *None*), `PATCH
  /api/artifacts/{id}` (`chat_enabled`, `chat_agent_id`), MCP
  `artifact_settings` (`chat_enabled`, `chat_agent`) and `agnes artifact
  settings --chat/--no-chat --chat-agent <slug|id|none>`. Every artifact
  response now carries `chat_enabled` and `chat_available` (switch AND
  opt-in); the pin (`chat_agent_id`, `chat_agent_name`) is manager-only.
  Ask-mode embed codes are minted only under the same two gates.
- **Reader menu "Ask Agnes"** and a detail-page **Ask** button, offered under
  the "Discuss in Agnes" guard whenever the artifact's chat is available —
  same tab, linking the companion page `/artifacts/<share id>/ask`
  (`docs/artifacts.md` → *Companion chat ("Ask Agnes")*).
