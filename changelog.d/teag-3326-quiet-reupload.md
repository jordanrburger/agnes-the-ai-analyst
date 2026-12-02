### Fixed
- **The quiet telemetry list no longer flags a person because a finished session was uploaded again.** An upload
  now counts only when the session's own last event falls within the quiet window, so the re-upload of a session
  that ended before it no longer looks like work without telemetry. The warning in `agnes telemetry status` follows.
