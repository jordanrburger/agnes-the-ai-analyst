### Added
- **Activity says when it counts only uploaded sessions.** Without session telemetry, Agnes gets only the Claude Code
  sessions `agnes push` uploads from the Agnes workspace, so Codex and other folders were missing with no sign of it.
  With the `telemetry_off_notice` switch on, My activity tells a person who holds no telemetry token (and whose sessions
  received no telemetry in the period shown) which sessions are counted and to run `agnes telemetry enable`, Adoption marks such people **Uploads only**, and Claude Code shows
  a one-line notice when a new session starts on a machine where telemetry is off and the server does not require it.
  See [Session telemetry](/documentation/session-telemetry).
