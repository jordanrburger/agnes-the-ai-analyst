### Fixed
- OpenTelemetry export now builds its batch span processor once per process instead of on every app lifespan, so forked child processes no longer crash on a dangling fork hook.
