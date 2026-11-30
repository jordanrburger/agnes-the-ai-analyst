### Changed
- **An artifact refresh now waits when a source asks it to slow down, instead of failing the number.**
  When an MCP tool answers a viewer refresh with "too many requests" and names a wait (an upstream
  HTTP 429 with `Retry-After`, or Agnes's own per-tool rate limit), the call is repeated after that
  wait, at least one second, as long as the wait ends before the run's `artifacts.limits.query_timeout_s`
  deadline; otherwise it still fails at once as before. This applies to fetches and to certified
  queries with MCP inputs, the same rule certify, the daily check and a direct run already follow.
