### Changed
- **Caddy now sends each request to the api replica with the fewest requests in
  flight.** Every proxy that uses `AGNES_API_UPSTREAM` (and the `mtier`
  profile's api replicas) uses least-connections balancing, and
  `AGNES_API_FAIL_DURATION` (default off) lets a deployment with several
  replicas skip one that is restarting. A deployment that lists several
  single-process api replicas then spreads load evenly instead of piling it
  onto a few processes; one with the default single upstream behaves as
  before. The older MCP SSE transport (`/api/mcp/sse`), whose sessions live in
  one process, now goes to the gateway upstream. The auto-upgrade's rolling
  recreate of `api1` … `apiN` replicas now also updates the other services
  afterwards and stops when a replica cannot be recreated. Setup:
  https://github.com/keboola/agnes-the-ai-analyst/blob/main/docs/DEPLOYMENT.md#several-single-process-api-replicas
