### Fixed
- **Activity center → Sessions no longer shows every session as "waiting"
  forever.** The Processing column read the state of the session processor
  that searched transcripts for facts to remember, which was deleted with the
  legacy corporate-memory pipeline, so no session ever left "waiting". It now
  shows whether the server has counted the session's usage, the same step
  that fills in its tokens and cost, usually within minutes of the upload. The
  Facts kept column is gone: corporate memory now learns from conversations
  through session analysis, and what it notes there is reviewed before it
  becomes shared knowledge rather than counted per session.
- **The admin health pulse (`GET /api/admin/activity/health`,
  `agnes admin activity health`) is no longer stuck at "Degraded:
  memory_pipeline".** Its `memory_pipeline` field watched the same deleted
  processor, so it read "idle 1h+" and held the overall status at yellow on
  every instance. The field is removed; corporate memory's own loop health is
  `GET /api/memory/pipeline`.

### Removed
- **BREAKING** `GET /api/me/stats/sessions` rows no longer carry
  `pipeline_status` and `items_extracted`; `processed` is the session's
  processing state. `GET /api/admin/activity/health` no longer returns the
  `memory_pipeline` item.
