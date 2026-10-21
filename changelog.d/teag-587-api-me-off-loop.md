### Fixed
- **`GET /api/me` no longer stalls other requests.** The identity read now runs
  off the event loop and shares one request-scoped lookup cache, so concurrent
  calls stop queueing behind each other and repeated group and user lookups
  within one call are reused unless an authorization change invalidates them.
