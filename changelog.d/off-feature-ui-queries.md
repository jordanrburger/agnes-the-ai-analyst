### Fixed
- **Chat, Agents and the agent builder no longer call switched-off features.**
  With Collaborative Sessions turned off, chat no longer asks for
  collaborative sessions and an existing session's channel hides its session
  actions. With handoff chains turned off, the agent panel no longer asks for
  them. The browser console no longer shows failed requests for either. The
  bootstrap now carries the `collaborative_sessions` and
  `agent_handoff_chains` guards the pages read.
