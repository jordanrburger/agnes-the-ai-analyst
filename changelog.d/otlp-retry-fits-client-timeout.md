### Fixed
- **Session telemetry is no longer dropped when the ingest is busy.** With all
  OTLP ingest slots taken, `/api/otlp/v1` waited 5 s and answered `503` with
  `Retry-After: 5`. Claude Code's exporter drops a batch whose retry would not
  finish within its 10-second export timeout, so every such batch was lost.
  The endpoint now waits up to 4 s for a slot and asks for a retry after 1 s,
  so the retry fits.
