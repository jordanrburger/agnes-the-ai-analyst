### Changed
- **Datadog receives the per-endpoint request counter for 5xx responses only.**
  `agnes.http.requests.count` no longer carries any other status, which was
  over 99% of it. A dashboard or monitor that counts all requests with it must
  move to `agnes.http.request.duration.count` before the upgrade, or it counts
  only errors. The app's own `/metrics` still exposes every status. An instance
  picks this up once its `docker-compose.yml` is refreshed.
