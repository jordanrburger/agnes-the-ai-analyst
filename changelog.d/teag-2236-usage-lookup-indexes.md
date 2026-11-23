### Fixed
- **Telemetry processing no longer keeps the database busy on a large instance.** Migration
  `0584_usage_lookup_idx` indexes `usage_turns (turn_uuid)` and `usage_session_summary (session_id)`, the two
  lookups every telemetry projection and session upload runs. On a test instance seeded with 13 million turns and
  542 thousand sessions, both lookups went from 116 ms and 234 ms on average to about 0.13 ms, and the database
  used 1.2 instead of 3.0 cores under the same load. On an instance with more than a million rows in a table the
  index is not built at startup; the server log names the `CREATE INDEX CONCURRENTLY` statement to run once,
  off-peak.
