### Changed
- **The OpenTelemetry Collector reads the app's metrics every 30 seconds
  instead of every 60.** A dashboard that rates the request counters and
  latency histograms over its default window now shows data on short time
  ranges instead of empty panels. Host, container and Postgres metrics keep
  their 60-second interval. See `docs/otel-collector.md`.
