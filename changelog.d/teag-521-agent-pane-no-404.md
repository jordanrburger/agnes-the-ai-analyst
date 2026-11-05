### Fixed
- **Opening an agent that has no conversation yet no longer logs a failed request.** With agent
  conversations on, the conversation pane on `/agents` checks the caller's conversation list
  (`GET /api/v1/agent-conversations`) before asking for the agent's conversation, so an agent never
  chatted with sends no `GET /api/v1/agents/{agent_id}/conversation` that answers 404; the first
  message and an agent link create the conversation the same way. The endpoint still answers
  `404 conversation_not_found` for an agent without a conversation.
