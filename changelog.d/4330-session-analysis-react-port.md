### Internal
- `/api/admin/session-analysis/*` routes now declare their response schemas
  (the extraction disclosure as one shape per `state`), so the web app's
  generated API types cover them. The JSON is unchanged, except that each
  `detail` entry of `POST /run` now always carries both `reason` and `stats`
  (`null` when not applicable).
- A React version of `/admin/session-analysis` is built behind `spa: false`
  (staged): overview, conversations with filters and a detail panel, the audit
  checks, topics with a drill-through panel, the prompt disclosure and
  "Run now". Admins keep seeing the current page until the next batch
  switch-over.
