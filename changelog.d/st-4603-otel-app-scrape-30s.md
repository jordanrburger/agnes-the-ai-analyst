### Changed
- **The OpenTelemetry Collector reads the app's metrics every 30 seconds
  instead of every 60.** A dashboard that rates the request counters and
  latency histograms over its default window now shows data on short time
  ranges instead of empty panels. Every other receiver keeps its interval.
  See `docs/otel-collector.md`.
