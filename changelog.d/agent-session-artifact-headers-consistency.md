### Fixed
- `GET /api/v1/sessions/{id}/artifacts/{artifact_id}` now builds its download
  headers from the shared `_attachment_headers` helper instead of picking out
  only `Content-Disposition`, so the response also carries
  `Cache-Control: private, no-store` like every other authenticated download.
  `X-Content-Type-Options: nosniff` was already present on this route via the
  app-wide `SecurityHeadersMiddleware` default, which this change does not
  affect.
