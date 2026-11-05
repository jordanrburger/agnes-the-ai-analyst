### Fixed
- **Chat no longer asks for the agent panel while the `agent_panel` switch is
  off.** Opening a channel (`/chat?channel=<id>`) requested
  `GET /api/v1/agents/{agent_id}/panel` as soon as the channel loaded, which
  answered `404 agent_panel_disabled` and left an error in the browser console,
  and a conversation with an agent showed the Agent panel button, which opened
  a panel that could not load. Both now follow the switch: with it off the
  channel view makes no panel request and a conversation shows no Agent panel
  button; with it on they behave as before. `GET /api/page-data/chat` gains an
  `agent_panel` field the chat page reads.
