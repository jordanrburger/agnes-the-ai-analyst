### Fixed
- **A gated feature now answers with its own status instead of a misleading one.**
  The semantic-model builder turn refuses non-admins with `403 studio_disabled`
  while the Studio is off, instead of spending an LLM call on a draft they cannot
  save. Creating an inbound trigger answers `403 inbound_triggers_disabled`
  while `agents.inbound_triggers.enabled` is off, instead of handing out a fire
  URL that answers 404. `PUT /api/sharing/{type}/{id}` answers
  `422 users_not_supported_for_resource_type` when a non-empty `users` is sent for anything
  but an artifact, instead of ignoring it. `POST /api/v1/agents/{slug}/responses`
  answers `429 budget_exhausted` (was 502) once the agent's monthly token budget
  is spent. A new schedule no longer shows a `last_run_at` for a run that never
  happened. `POST /api/marketplaces/{id}/sync` answers `502` naming the
  repository URL (was 500 carrying the git error text, which could include a
  server path).
