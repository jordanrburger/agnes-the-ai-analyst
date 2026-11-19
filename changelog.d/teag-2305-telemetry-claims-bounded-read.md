### Fixed
- **Reading an identity's telemetry claims no longer scans all stored
  telemetry.** `agnes admin telemetry claims` (and its API and MCP tool) read
  every stored telemetry batch of the last 7 days and its queries could run for
  minutes, so many reads in a row held database connections the telemetry
  receiver needed and it refused incoming sessions. It now reads one day at a
  time, newest first, and stops once it has enough (tens of milliseconds
  measured on a large instance with the telemetry batch index; migration 0369
  skips that index on large instances, so build it off-peak there). Its queries
  are also cancelled after `session_telemetry.claims_statement_timeout_s`
  (10 s) each or `session_telemetry.claims_read_timeout_s` (20 s) together,
  and the read then answers `503 identity_claims_timeout`; both are set in
  `/admin/server-config`.
