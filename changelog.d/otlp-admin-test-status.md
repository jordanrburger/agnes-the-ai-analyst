### Added
- **Trace export can be set up and checked from `/admin/server-config`.** A new
  *Trace export* card stores or clears the collector's auth headers (the `otlp/headers`
  vault row), sends one test span (`agnes.otlp.connection_test`) to the configured
  collector and reports how it answered, and shows the export posture: where the
  collector comes from, its host, whether the headers are set and readable, and the
  effective `observability.content_export` policy. The policy is displayed only; it still
  changes only in `instance.yaml`, and the recorded basis text is never returned. Also
  available as `agnes admin telemetry otlp-test` / `otlp-status` and
  `POST /api/admin/observability/otlp-test` / `GET /api/admin/observability/otlp-status`.
  The test is limited to 20 an hour per client address. See `docs/observability.md` →
  *OpenTelemetry export*.
