### Fixed
- **Reading an identity's telemetry claims no longer runs one scan over all
  stored telemetry.** `agnes admin telemetry claims` (and its API and MCP tool)
  searched every stored telemetry batch of the last 7 days in one query that
  could run for minutes, so many reads in a row held database connections the
  telemetry receiver needed and it refused incoming sessions. It now searches
  today first, then one earlier day at a time, through the identity's latest 100 sessions
  (was 500), and stops searching older days once it has enough (tens of
  milliseconds measured on a large instance with the telemetry batch index;
  migration 0369 skips that index on large instances; where it did, build it
  as the server configuration guide describes). Each query is also cut off after
  `session_telemetry.claims_statement_timeout_s` (10 s) or when the
  `session_telemetry.claims_read_timeout_s` (20 s) shared by all of them runs
  out, and the read then answers `503 identity_claims_timeout`; both are set in
  `/admin/server-config`.
