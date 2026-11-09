### Fixed
- **A token pasted into a Claude Code or Codex session no longer reaches the
  session store or the analysis model over live telemetry.** The server now
  replaces JWT-shaped strings with `[REDACTED-JWT]` in a telemetry event's
  content and command before storing it, as `agnes push` already did for
  uploaded transcripts. Raw request bodies keep it for their 7-day window.
