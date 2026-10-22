### Fixed

- **Projects on the home page can count sessions known only from live telemetry.** The telemetry
  endpoint accepts an `X-Agnes-Folder` header with a fingerprint of the session's folder and stores
  the first one a session sends; Projects counts these fingerprints together with the same
  fingerprint of uploaded sessions' working directory, so one folder counts once whichever way its
  sessions arrived. While some sessions arrive without a folder, the tile says what share of the
  window's sessions it counts ("distinct folders, from 62% of sessions"). `GET /api/me/home-stats`
  returns that count as `projects_covered`. Marking a session private clears its fingerprint. No
  client sends the header yet; that ships separately.
