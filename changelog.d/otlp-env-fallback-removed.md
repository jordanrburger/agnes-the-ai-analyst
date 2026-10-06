### Removed
- **BREAKING** **The OTLP trace export no longer reads `OTEL_EXPORTER_OTLP_ENDPOINT`,
  `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT`, `OTEL_EXPORTER_OTLP_HEADERS` or
  `AGNES_OTEL_CAPTURE_CONTENT`.** The instance is the only source: set
  `observability.otlp.endpoint` in `/admin/server-config` and the collector's headers
  with `agnes admin telemetry otlp-headers set`; content export follows
  `observability.content_export` alone. A deployment that still sets the variables
  exports nothing until the endpoint is set in the instance; the variables can then be
  dropped. An endpoint set in the instance reaches public https addresses only; a
  collector on a private network needs the deployment to pin the endpoint with
  `AGNES_CONFIG_ENDPOINT_LOCKS` (see the private-collector entry under Added). The
  `customer-instance` Terraform module
  drops `otlp_endpoint`, `otlp_headers_secret` and `otlp_capture_content` from both VM
  object types, with the Secret Manager grant for the headers secret and the `.env`
  lines they wrote; a root that still passes them keeps planning, and the fields are
  ignored. `kai_agent_broker_otlp_enabled` now requires only `kai_agent_enabled`.

### Changed
- **The embedded engine's telemetry relay never fails a turn for want of a collector.**
  `/api/kai/tickets` issues the `otlp` ticket on every turn, and
  `POST /api/broker/otlp/v1/{signal}` without a configured collector (unset, refused, or
  a vault row that cannot be read or is not a safe header set) accepts and drops the
  batch with the signal's empty OTLP success response instead of answering
  `503 otlp_export_not_configured`. Clearing the collector no longer takes chat down
  on an engine that exports its own spans, and the engine's `HOST_BROKER_OTLP_URL` and
  the collector can be set in either order.
