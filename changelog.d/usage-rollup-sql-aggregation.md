### Fixed
- **The hourly usage processor no longer runs the API out of memory on large
  instances.** The marketplace usage rollup rebuild now groups events in the
  database instead of loading every raw usage event into the API worker, so a
  full rebuild over millions of events finishes instead of being OOM-killed and
  retried every hour, and marketplace usage counts refresh again.
