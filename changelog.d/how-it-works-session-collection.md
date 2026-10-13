### Changed
- **`/how-it-works` → "Where your data goes" now explains how AI sessions
  reach the instance.** It describes the two ways a Claude Code or Codex session
  arrives (upload after the session from the workspace folder, and live
  telemetry from any folder once it is turned on centrally or with
  `agnes telemetry enable`), who can read sessions, what `/agnes-private` does
  and does not cover, how to turn each path off, and that cloud sessions and
  Cowork do not reach the instance. The live-telemetry parts show only on a
  Postgres-backed instance, the only one that accepts telemetry.

### Fixed
- **`/privacy` no longer claims `/agnes-private` keeps a session entirely off
  the server.** It stops the upload and deletes an uploaded copy; live
  telemetry is not stopped by it. The page, the onboarding home page and the
  "Privacy and your data" guide now say so.
