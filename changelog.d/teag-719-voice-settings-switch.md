### Fixed
- **Voice settings follow the `voice_calls` switch.** With voice calls off,
  `GET`/`PUT /api/v1/agents/{agent_id}/voice-settings` (and so
  `agnes agent voice-settings`) and `GET /api/v1/voice/calls/current` now
  answer `404 voice_calls_disabled`, like the agent's instruction artifact
  route, instead of letting an owner or admin turn calls on and take a
  permanent Agent Extension from the pool.
