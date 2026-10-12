### Fixed
- **`/agnes-private` now also erases the transcript from live session
  telemetry.** Marking a Claude Code or Codex session private (`/agnes-private`,
  `agnes mark-private`) used to stop only `agnes push`; with `agnes telemetry
  enable` the session kept streaming its prompts and answers to the server, where
  administrators could read them. The server now erases the content it already
  stored for that session (prompts, answers, tool inputs and outputs), deletes
  the raw export batches that carry it and the facets derived from it, and keeps
  later telemetry of the session without content. The session stays listed with
  its token counts, cost, models, timing and tool names. A mark the server could
  not receive is retried by the next `agnes push` or `agnes update`. New endpoint
  `PUT /api/upload/private-sessions/{session_id}` (capability `session-private`);
  Postgres only.
