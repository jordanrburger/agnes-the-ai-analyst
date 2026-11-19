### Changed
- **Caddy now sends each request to the api replica with the fewest requests in
  flight.** Every proxy that uses `AGNES_API_UPSTREAM` (and the `mtier`
  profile's api replicas) uses least-connections balancing and skips an
  upstream it could not reach for a few seconds, so a deployment that lists
  several single-process api replicas spreads load evenly instead of piling it
  onto a few processes. A deployment with the default single upstream behaves
  as before. The older MCP SSE transport (`/api/mcp/sse`), whose sessions live in
  one process, always goes to the first reachable replica. The auto-upgrade's rolling recreate of `api1` … `apiN` replicas
  now also updates the other services afterwards. Setup:
  https://github.com/keboola/agnes-the-ai-analyst/blob/main/docs/DEPLOYMENT.md#several-single-process-api-replicas
