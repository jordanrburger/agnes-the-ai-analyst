### Fixed
- **`/agnes-private` now also covers live session telemetry.** Marking a Claude
  Code or Codex session private (`/agnes-private`, `agnes mark-private`) used to
  stop only `agnes push`; with `agnes telemetry enable` the session kept
  streaming to the server and stayed readable to administrators. The server now
  deletes the telemetry it already stored for that session, including the raw
  export batches that carry it, and drops every later event of it. A mark the
  server could not receive is retried by the next `agnes push` or `agnes
  update`. New endpoint `PUT /api/upload/private-sessions/{session_id}`
  (capability `session-private`); Postgres only.
