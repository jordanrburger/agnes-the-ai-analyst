### Fixed
- **Reading an identity's telemetry claims no longer runs for minutes.**
  `agnes admin telemetry claims` (and its API and MCP tool) read every stored
  telemetry batch of the last 7 days and could run for minutes, so many reads in
  a row held database connections the telemetry receiver needed and it refused
  incoming sessions. It now reads one day at a time, newest first, and stops
  once it has enough (tens of milliseconds measured on a large instance with
  the telemetry batch index; migration 0369 skips that index on large
  instances, so build it off-peak there). The database part of each read is
  also cut off after `session_telemetry.claims_statement_timeout_s` (10 s) per
  statement or `session_telemetry.claims_read_timeout_s` (20 s) in total and
  then answers `503 identity_claims_timeout`; both are set in
  `/admin/server-config`.
