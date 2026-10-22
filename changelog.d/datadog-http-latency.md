### Added
- **Datadog receives per-endpoint HTTP latency and status counts.** The app's
  `com.datadoghq.ad.checks` label in `docker-compose.yml` now also ships
  `agnes_http_request_duration_seconds` as `agnes.http.request.duration.sum`
  and `.count` (exact mean time to response headers per endpoint) and `agnes_http_requests_total` as
  `agnes.http.requests.count`,
  tagged with the matched route template (`path_template`), `method` and, on
  the count, `status`. An instance whose host runs the Datadog agent picks it
  up when its `docker-compose.yml` is refreshed: the managed auto-upgrader does
  that on every upgrade, a hand-managed deployment with its usual `git pull`
  and a recreate of the `app` container. No Terraform change. See
  `docs/observability.md`.
