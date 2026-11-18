### Fixed
- **Admin → Telemetry opens at once on a large instance.** The page no longer waits for its headline
  numbers: the usage cards and the "Telemetry gone quiet" list each load on their own and offer Try
  again when they fail, and the page asks for the headline numbers once instead of twice. The headline
  counts are now read in one pass without sorting every event in the window, and the quiet list reads
  each table once instead of once per token holder (on a seeded copy with 5 million events in 7 days:
  counts 13 s to 3.4 s, quiet list 7.7 s to under 1.5 s).
- Migration `0578_usage_events_time_idx` adds an index on `usage_events (occurred_at)` for every
  windowed telemetry read. On an instance with more than a million usage events it is not built at
  startup; the server log names the `CREATE INDEX CONCURRENTLY` statement to run once, off-peak
  (counts then 2.2 s at 7 days and 0.25 s at 1 day on the same copy).
