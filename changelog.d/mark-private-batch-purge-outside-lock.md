### Fixed
- **Marking a session private no longer stalls telemetry ingest for everyone.**
  The search for the session's raw export batches used to run inside the
  request, in the transaction that holds the session's lock, so on a busy
  instance one mark could block every OTLP request and exhaust the API's
  database pool. The mark now commits at once and a worker job
  (`private-session-batch-purge`) deletes the batches in the background, one
  session at a time per instance. A private session's telemetry sent under
  another account no longer leaves a raw copy behind.
