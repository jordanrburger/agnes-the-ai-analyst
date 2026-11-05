### Fixed
- **Chat no longer asks for the agent picker when agent profiles are switched off.** With
  `agent_profiles.enabled: false`, opening `/chat` or a conversation sent
  `GET /api/v1/agents?runnable=true&view=picker`, got a 403 `agent_profiles_disabled` and logged a
  console error although chat worked. `GET /api/page-data/chat` now returns `agent_profiles` and the
  chat page skips the picker request when it is off.
