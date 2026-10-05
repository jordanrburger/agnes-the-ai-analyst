### Added
- **The OTLP trace export can reach a collector on a private network.** When the
  deployment pins `observability.otlp.endpoint` with `AGNES_CONFIG_ENDPOINT_LOCKS`
  (the `customer-instance` module's `config_endpoint_locks`), the endpoint may resolve
  to an RFC 1918 or IPv6 unique-local address and may use plain `http`, then to such an
  address only. This covers the app's own spans, the embedded engine's relay and
  **Send test**. An endpoint an admin sets in `/admin/server-config` stays public
  https only; loopback, link-local (the cloud metadata address) and the other special
  ranges are refused in every case. `GET /api/admin/observability/otlp-status` and
  `agnes admin telemetry otlp-status` report `endpoint_pinned`. The `customer-instance`
  module's `config_endpoint_locks` now accepts the brackets of an IPv6 address, so a
  collector can be pinned by its IPv6 address too.
