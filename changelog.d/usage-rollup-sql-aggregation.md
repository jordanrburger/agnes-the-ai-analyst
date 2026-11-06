### Fixed
- **The hourly usage processor no longer loads every usage event into the API
  worker.** The marketplace usage rollup rebuild now groups events in the
  database and streams the grouped rows, so a full rebuild on an instance with
  millions of events stays within the worker's memory instead of being
  OOM-killed and retried every hour, and marketplace usage counts refresh again.
