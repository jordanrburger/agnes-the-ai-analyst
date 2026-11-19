### Fixed
- **Uploading a long session transcript no longer stalls incoming telemetry.**
  A re-upload now merges the earlier events of the session in a few set-based
  statements and writes only the events that changed, so it holds the
  session's lock for a fraction of the time and the telemetry drain, which
  waits on that lock, keeps moving.
