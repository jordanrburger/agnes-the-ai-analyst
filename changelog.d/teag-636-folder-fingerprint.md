### Fixed

- **Projects on the home page counts sessions known only from live telemetry.** On macOS and Linux,
  the Claude Code telemetry helper script now sends an `X-Agnes-Folder` header with a fingerprint of
  the session's folder (SHA-256 of its path, not the path), and machines get the new script on their
  next `agnes update` or `agnes telemetry enable`. The server stores the first fingerprint a session
  sends; Projects counts these together with the same fingerprint of uploaded sessions' working
  directory, so one folder counts once whichever way its sessions arrived. While some sessions arrive
  without a folder (Windows, Codex, machines not updated yet), the tile says what share of the
  window's sessions it counts ("distinct folders, from 62% of sessions"); `GET /api/me/home-stats`
  returns that count as `projects_covered`. Marking a session private clears its fingerprint.
