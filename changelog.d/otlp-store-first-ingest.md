### Added
- **Session telemetry no longer gets lost when processing is slow.** With the new
  `otlp_store_first` switch on (off by default; Instance settings), the telemetry
  receiver stores each batch with a synchronous commit and answers `200` at once;
  the worker's own `ingest` lane then turns it into sessions and events within
  seconds. Clients are no longer refused or timed out because a session lock or
  the database is slow, and a batch the server cannot read is kept as failed for
  7 days instead of being answered `400`. The receiver asks clients to retry
  (`503`, `Retry-After: 1`) only while waiting batches hold more than 512 MiB.
  `agnes admin telemetry ingest-status`, `GET /api/admin/telemetry/ingest` and the
  MCP tool `admin_telemetry_ingest_status` show the telemetry inbox: waiting
  batches and bytes, how long the oldest has waited, and failed batches by reason.
  On Telemetry health, failed batches waiting in the inbox show as **Events
  missing** until they are processed or expire; each is counted once, as the
  request that stored it.
  Off: requests do the session work themselves, as before, and the worker still
  empties whatever is left in the inbox. Needs the Postgres app-state backend.
