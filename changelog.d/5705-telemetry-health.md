### Added
- **See whether session telemetry is being refused or kept up with.** With the
  `telemetry_health` switch on, the **Telemetry health** page (from the menu
  of the Telemetry page), `agnes admin telemetry health`, the MCP tool
  `admin_telemetry_health` and `GET /api/admin/telemetry/health` show, for the
  last hour, 24 hours, 7 or 30 days: the requests the telemetry receiver
  refused (busy, database unavailable, too large, undecodable, client gone,
  token refused), how close its slots are to the limit, how far the usage
  reports are behind what was received, and who is covered (required people,
  new senders, sessions that count toward nobody, tokens the server refuses
  and whose they are). The verdict never says nothing was lost: missing events
  are not measured yet, and the page lists what it cannot see.

### Internal
- The telemetry receiver counts every answer in memory per process and writes
  the counts once every 10 seconds into `otlp_outcome_minutes`,
  `otlp_rejected_token_minutes` and `otlp_lock_wait_minutes` (kept 30 days),
  whether or not the page is switched on, so the history exists when it is
  turned on. Nothing is written per request, and a failed write keeps the
  counts for the next one.
