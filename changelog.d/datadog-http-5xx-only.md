### Changed
- **Datadog receives the per-endpoint request counter for 5xx responses only.**
  `agnes.http.requests.count` no longer carries 2xx, 3xx and 4xx series, which
  were over 99% of it and which no dashboard or monitor read; a request count
  per endpoint comes from `agnes.http.request.duration.count`. The app's own
  `/metrics` still exposes every status. An instance picks this up once its
  `docker-compose.yml` is refreshed.
