### Fixed
- **Chat, Agents and the agent builder no longer call switched-off routes on load.**
  The pages stopped asking `/api/me/preferences/approval-level` while
  `approval_levels` is off (404), `/api/v1/agent-conversations` while
  `agent_conversations` is off (409) and `/api/v1/agent-threads/{id}` while
  `agent_topics` is off (409), so the browser console stays free of those
  errors. The bootstrap's `flags.guards` now carries `approval_levels` and
  `agent_topics` next to `agent_conversations`.
