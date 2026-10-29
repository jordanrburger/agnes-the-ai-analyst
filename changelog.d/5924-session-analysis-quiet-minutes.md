### Added
- **Chat conversations can be analysed after a longer quiet period.** `session_analysis.quiet_minutes` (5 to 1440,
  default 5, unchanged behaviour) sets how long a chat conversation must have had no new message before session
  analysis reads it. A conversation that pauses and resumes is analysed, and billed, once per burst, so a longer wait
  merges bursts into one call. Set it in `/admin/server-config`; see `docs/session-analysis.md`.
