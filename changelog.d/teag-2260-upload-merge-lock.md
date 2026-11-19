### Fixed
- **Re-uploading a long session transcript blocks incoming telemetry for a
  much shorter time.** The upload now merges the earlier events of the session
  in a few set-based statements and writes only the events that changed, so it
  holds the session's lock for a fraction of the time. The telemetry drain
  still waits on that lock until the upload commits.
