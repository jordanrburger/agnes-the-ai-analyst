### Fixed
- **`POST /api/query`, the MCP `query` tool and `GET /api/v2/catalog` cost less
  server CPU per call, so parallel calls finish sooner.** Each call now looks up
  the caller's groups, grants and admin status once instead of up to ten times,
  and no request walks the whole route table to look for application-wide rate
  limits that Agnes never sets (the auth endpoints keep their per-route limits).
  Parallel calls on a single-process instance still share its CPU, so ten at
  once still take longer than one.
