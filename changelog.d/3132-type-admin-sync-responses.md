### Internal
- `GET /api/admin/registry`, `GET /api/sync/status`, `POST /api/sync/trigger`
  and `GET /api/jobs/{job_id}` — the routes the `/admin/sync` dashboard polls
  and triggers — now declare `response_model`s, so the SPA client generates
  typed responses instead of untyped fetches. The serialized payloads are
  unchanged.
