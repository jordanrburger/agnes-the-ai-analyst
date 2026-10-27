### Fixed
- **Claude Code telemetry is no longer cut short on slow answers or at exit.**
  `agnes telemetry enable` and `agnes update` now also set
  `OTEL_EXPORTER_OTLP_TIMEOUT=25000` and `CLAUDE_CODE_OTEL_SHUTDOWN_TIMEOUT_MS=10000`
  in `~/.claude/settings.json`. The exporter then has time to retry a busy answer
  up to five times, instead of once at most within 10 s. On exit, Claude Code waits
  up to 10 s for its last batches, instead of dropping them after 2 s. The managed
  settings template in `docs/session-telemetry-managed-machines.md` carries the
  same two lines for fleets.
