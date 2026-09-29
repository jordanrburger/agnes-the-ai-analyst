### Added
- **OTLP trace export can be configured in the instance, without a restart.** The
  collector is `observability.otlp.endpoint`, editable in `/admin/server-config`
  (*Trace export (OTLP)*), and its auth headers are the write-only vault secret
  `otlp/headers`, set with `agnes admin telemetry otlp-headers set` or
  `PUT /api/admin/observability/otlp-headers`. The endpoint must be https and is
  reached only through the SSRF-safe client (public addresses, pinned connection, no
  redirects), since the vault headers are sent there. Both are read at run time: setting,
  repointing or clearing the endpoint and rotating the headers take effect within one
  export batch in every process, and the embedded engine's telemetry relay follows the
  same collector. A deployment can pin the endpoint with `AGNES_CONFIG_ENDPOINT_LOCKS`.
  See `docs/observability.md` → *OpenTelemetry export*.

### Changed
- **`OTEL_EXPORTER_OTLP_ENDPOINT` / `OTEL_EXPORTER_OTLP_HEADERS` are now a deprecated
  fallback.** They still work while `observability.otlp.endpoint` is unset, and a
  process using them logs a one-time warning. Once the endpoint is set in the instance
  it wins, and its headers come from the vault only, never from the environment. The
  fallback will be removed in a later release; `docs/observability.md` has the three
  steps to move an instance off it.

### Fixed
- **An OTLP auth header value an HTTP client would refuse is refused on save.** Both
  `otlp/headers` and the usage-telemetry headers now accept printable ASCII only, with
  no leading or trailing space: a pasted `%20Bearer …` used to be stored and then
  quoted in full by the HTTP client's error, which the OTLP exporter logs.
