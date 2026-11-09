### Fixed
- **Session analysis of a telemetry session is deleted with the session.**
  When session-store retention or an account purge removes a session received
  over telemetry, its facets, memory signals and proposal evidence go with it,
  as they already did for uploaded transcripts, unless another session, usage
  summary or transcript file still holds the session id. The daily
  `retention-prune` now also sweeps analysis whose source is already gone,
  once it is 7 days old, on every instance (trail `session_analysis_orphans`).
