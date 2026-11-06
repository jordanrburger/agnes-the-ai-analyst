### Fixed
- **The hourly usage processor no longer loads every raw usage event into the
  API worker.** The marketplace usage rollup rebuild now groups events by day,
  user and item in the database and, on Postgres, streams the grouped rows
  instead of fetching them all at once. On instances with millions of events
  this removes the memory spike that got the API worker OOM-killed during the
  rebuild, so marketplace usage counts refresh again.
