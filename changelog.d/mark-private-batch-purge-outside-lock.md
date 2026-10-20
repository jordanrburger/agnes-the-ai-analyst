### Fixed
- **Marking a session private no longer stalls telemetry ingest for everyone.**
  The search for the session's raw export batches used to run inside the
  transaction that holds the session's lock, so on a busy instance one mark
  could block every OTLP request and exhaust the API's database pool. The
  batches are now deleted after the mark commits, one session at a time per
  instance; a mark that finds another deletion running answers with
  `telemetry_batches` in `failed`, and the CLI retries it on its next push.
