### Fixed
- The service-account token route no longer says a telemetry token "never expires" when it refuses `ttl_seconds`; it now says to use `expires_in_days` (`null` for no expiry). The 90-day default is unchanged.
- `agnes telemetry enable` no longer mints a never-expiring token when no Claude Code or Codex target can be enabled.
