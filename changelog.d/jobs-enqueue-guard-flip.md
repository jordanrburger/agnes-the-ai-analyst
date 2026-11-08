### Fixed
- **Session projections no longer fail to queue under load.** When a worker
  claimed a session's queued projection while new telemetry for that session
  was being queued, the enqueue failed with an `AssertionError` ("session
  projection: could not queue …"). The enqueue now retries the insert once the
  guard allows it.
