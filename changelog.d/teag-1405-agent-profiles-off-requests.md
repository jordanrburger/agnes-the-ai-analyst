### Fixed
- **Pages no longer ask for agents while agent profiles are switched off.**
  With `agent_profiles` off, My watches (`/me/artifact-watches`), the Watch
  dialog on Artifacts and on an artifact's page, the artifact's reminder agent
  setting, Home and the Inbox still requested `GET /api/v1/agents`,
  `/api/v1/agents/index` or `/api/v1/agent-schedules`, and a chat link to an
  agent (`/chat?agent=<ref>`) with `agent_conversations` on requested
  `GET /api/v1/agent-conversations`. Each answered
  `403 agent_profiles_disabled` and left an error in the browser console. They
  now follow the switch: with it off none of these requests is sent and the
  Watch forms treat agents as turned off; with it on they behave as before.

### Internal
- **Removed the unused agent-panel and chat-starters islands.** No page mounted them
  since the Jinja chat and home were retired; the chat's agent pane keeps the
  same panel body.
