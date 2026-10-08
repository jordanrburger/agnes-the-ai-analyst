### Fixed
- **Sessions received over telemetry can be downloaded from the Activity
  center.** A Claude Code or Codex session sent with `agnes telemetry enable`
  has no uploaded file, so its row showed no Download link. The link now
  appears and saves the session as JSONL, rebuilt from what the server stored.
  Only the person who owns the session can download it there.
