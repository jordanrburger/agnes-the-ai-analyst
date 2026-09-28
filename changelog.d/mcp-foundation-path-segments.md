### Fixed
- **MCP foundation tools can no longer be steered off their own route by a
  path-shaped argument.** Every tool interpolated its `job_id`/`slug`/
  `table_id`/… argument raw into the request URL, and httpx's dot-segment
  normalization turned `admin_job_get(job_id="../admin/users")` into
  `GET /api/admin/users` with the caller's own token — a read-only tool
  scoped to one resource became "GET any server path as the caller". Every
  caller-controlled segment now goes through one `_path_segment` helper
  (percent-encoded, with a bare `.`/`..` spelled `%2E`), so the request
  stays on the intended route and an unknown id answers 404/400 as before.
