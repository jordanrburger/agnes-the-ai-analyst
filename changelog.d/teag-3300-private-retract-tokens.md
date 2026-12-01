### Fixed
- **Marking an uploaded session private no longer drops its tokens.** Removing a
  transcript that was merged into a telemetry session, by marking the session
  private or deleting the upload, now restores the telemetry it had replaced
  instead of deleting it, so the session keeps all its tokens. A transcript
  uploaded after the session went on also no longer drops the newer model
  calls telemetry recorded without request ids. Tokens already lost this way
  do not come back.
