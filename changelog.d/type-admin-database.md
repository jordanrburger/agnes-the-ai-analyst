### Fixed
- `GET /api/admin/db/job/{job_id}` now redacts the password in
  `target_url_pinned_ip` / `source_url_pinned_ip` the same way it already did
  for `target_url` / `source_url` — closing a window where a queued-but-not-
  yet-picked-up migration job exposed the live database credentials through
  the pinned-IP fields.

### Internal
- `GET /api/admin/db/state`, `POST /api/admin/db/migrate`,
  `GET /api/admin/db/job/{job_id}` and `POST /api/admin/db/cancel/{job_id}`
  now declare a `response_model`, typing the API the `/admin/database` React
  page reads through the generated `schema.d.ts`.
