### Fixed
- **The hourly usage processor no longer loads every raw usage event into the
  API worker.** The marketplace usage rollup rebuild now groups events by day,
  user and item in the database and, on Postgres, streams the grouped rows
  instead of fetching them all at once. This cuts the memory the rebuild needs
  on instances with millions of usage events, where it could get the API
  worker OOM-killed and leave marketplace usage counts stale.
