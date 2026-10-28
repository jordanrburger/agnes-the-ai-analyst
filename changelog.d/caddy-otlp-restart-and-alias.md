### Fixed
- **Telemetry is no longer dropped while the app restarts, or when sent to a
  retired address.**
  - While the app is unreachable, the proxy now answers `/api/otlp/*` with `503`
    and `Retry-After: 1`, so Claude Code retries within its export timeout. The
    maintenance answer's `Retry-After: 15` made the exporter drop the batch.
  - On a retired domain kept with `DOMAIN_ALIAS`, `/api/otlp/*` is now passed to
    the app instead of redirected with `308`, which the exporter does not follow.
