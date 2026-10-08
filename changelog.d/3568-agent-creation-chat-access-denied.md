### Fixed

- Starting an agent through the Agents API (`POST /api/v1/agents/{slug}/responses`, `POST /api/v1/agents/{slug}/sessions`, and so `agnes agent ask` and `agnes chat`) now answers `403 chat_access_denied` to a person whose account has no chat access, for every agent name, instead of `404 agent_not_found`, which hid the real cause. Callers with chat access, agent tokens and every other agent route answer as before. A client that matched `404` for such callers now receives `403`.
