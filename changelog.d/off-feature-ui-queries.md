### Fixed
- **Chat, Agents and the agent builder no longer call switched-off features.**
  With Collaborative Sessions or agent handoffs turned off, the pages stop
  asking for collaborative sessions and handoff chains, so the browser console
  shows no failed requests for them. The bootstrap now carries the
  `collaborative_sessions` and `agent_handoffs` guards the pages read.
