### Fixed
- **`/agnes-private` now also erases the session's content from live session
  telemetry.** Marking a Claude Code or Codex session private (`/agnes-private`,
  `agnes mark-private`) used to stop only `agnes push`; with `agnes telemetry
  enable` the session kept streaming its prompts, answers and tool inputs and
  outputs to the server, where administrators could read them. The server now
  erases that content for the session (messages, replies, tool inputs and
  outputs, shell commands), deletes the raw export batches that carry it and the
  facets derived from it, and keeps later telemetry of the session the same way.
  The session stays listed with its token counts, cost, models, timing and which
  tools, skills and subagents it used. A mark the server could not receive is
  retried by the next `agnes push` or `agnes update`. New endpoint
  `PUT /api/upload/private-sessions/{session_id}` (capability `session-private`);
  Postgres only.
