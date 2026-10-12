### Fixed
- **`/agnes-private` now also erases the conversation from live session
  telemetry.** Marking a Claude Code or Codex session private (`/agnes-private`,
  `agnes mark-private`) used to stop only `agnes push`; with `agnes telemetry
  enable` the session kept streaming its prompts and answers to the server, where
  administrators could read them. The server now erases the person's messages and
  the agent's replies it already stored for that session, deletes the raw export
  batches that carry them and the facets derived from them, and keeps later
  telemetry of the session without those messages. The session stays listed with
  its token counts, cost, models, timing, and the tools and skills it used. A
  mark the server could not receive is retried by the next `agnes push` or
  `agnes update`. New endpoint `PUT /api/upload/private-sessions/{session_id}`
  (capability `session-private`); Postgres only.
