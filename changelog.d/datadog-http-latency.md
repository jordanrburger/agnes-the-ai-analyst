### Added
- **Datadog receives per-endpoint HTTP latency and status counts.** The app's
  `com.datadoghq.ad.checks` label in `docker-compose.yml` now also ships
  `agnes_http_request_duration_seconds` as `agnes.http.request.duration.sum`
  and `.count` (exact mean time to response headers per endpoint) and `agnes_http_requests_total` as
  `agnes.http.requests.count`,
  tagged with the matched route template (`path_template`), `method` and, on
  the count, `status`. An instance picks it up once its `docker-compose.yml`
  is refreshed (the auto-upgrader does that on a normal upgrade) and its host
  agent meets the conditions in `docs/observability.md` → *Scrape
  config*. No Terraform change.
