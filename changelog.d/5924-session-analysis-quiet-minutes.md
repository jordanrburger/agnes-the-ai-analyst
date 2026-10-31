### Added
- **Chat conversations can be analysed after a longer quiet period.** With the `session_analysis_quiet_window` switch
  on (`session_analysis.quiet_window_enabled`, off by default), `session_analysis.quiet_minutes` (5 to 1440, default 5)
  sets how long a chat conversation must have had no new message before session analysis reads it. A conversation that
  pauses and resumes is analysed, and billed, once per burst, so a longer wait merges bursts into one call. While the
  switch is off the setting is ignored and the existing 5-minute wait applies. See `docs/session-analysis.md`.
