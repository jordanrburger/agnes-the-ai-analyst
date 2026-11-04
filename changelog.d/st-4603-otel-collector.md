### Added
- **A VM can send its monitoring to any OpenTelemetry backend, next to Datadog.**
  The Terraform module installs a pinned OpenTelemetry Collector on every VM
  whose instance sets `otel_collector_enabled = true`, sending host, container,
  app, Postgres, HTTP/TLS-check and heartbeat metrics plus container and
  host-job logs to the endpoint in the module's `otel_collector` object, with
  the token from its `token_secret`. Off by default; a VM picks it up on
  recreate.
  See `docs/otel-collector.md`.
- **The app image carries `org.opencontainers.image.version`**, so a log
  shipper can tag container logs with the release without reading the
  container's environment.
