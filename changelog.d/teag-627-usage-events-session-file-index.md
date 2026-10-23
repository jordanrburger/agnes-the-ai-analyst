### Fixed

- **Turning a telemetry session into usage rows no longer scans the whole usage history.** Every
  session projection deletes the session's earlier rows from the `usage_events` table by
  `session_file`, and that column had no index, so each projection read the whole table: about
  4 s per job on an instance with 3.4 million rows, enough for the projection queue to fall two
  hours behind. Migration `0382_usage_events_file_idx` adds the index. It builds during the
  startup migration when `usage_events` has up to 1 million rows. On a larger table it skips the
  build and logs a warning with the `CREATE INDEX CONCURRENTLY` statement an operator runs once,
  off-peak; until then projections work as before, just slowly. Erasing a session's rows uses the
  same index.
