### Changed
- **The OpenTelemetry Collector reads host and container metrics every 30
  seconds instead of every 60.** CPU, memory, disk, network, load, uptime and
  container CPU throttling get twice the resolution, so dashboards draw finer
  lines and catch shorter spikes. Postgres, the HTTP and TLS checks and the
  heartbeat files keep their intervals. See `docs/otel-collector.md`.
