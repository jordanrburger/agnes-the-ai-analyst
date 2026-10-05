### Fixed
- Marking a session private now also removes the copy of it that was already
  uploaded. The SessionStart sync uploads a session's transcript within
  seconds of it starting, so a session marked private later still sat on the
  server (and in usage data and analysis derived from it). `agnes mark-private`
  (and `/agnes-private`, and Codex running it) now deletes the uploaded
  transcript and everything derived from it through the new
  `DELETE /api/upload/sessions/{filename}`, which only ever touches the
  caller's own uploads. If the server cannot be reached, `agnes push` retries
  the removal; its `--json` output reports `retracted`, `retract_failed` and
  `retract_unsupported`. A server without the new `session-retract`
  capability is left alone and the CLI says it cannot remove the copy.
