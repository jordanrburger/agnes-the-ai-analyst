### Changed
- **On a deployment with several api replicas, a replica that has just
  restarted can stop drawing a disproportionate share of the short non-MCP
  API requests while the MCP clients of the other replicas stay
  connected.** Give each replica a second network alias and list those in
  `AGNES_API_STREAM_UPSTREAM` on the `caddy` service: Caddy then sends the
  MCP transport (`/api/mcp/http`) through that list and counts its requests
  separately from those on the ordinary API upstreams. Unset or empty, routing does
  not change; the new `caddy` environment entry still makes the first
  `docker compose up` that includes `caddy` recreate it once, which drops its
  open connections.
