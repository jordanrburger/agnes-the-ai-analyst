### Changed
- **On a deployment with several api replicas, a replica that has just
  restarted can stop drawing nearly every short request while the MCP clients
  of the other replicas stay connected.** Give each replica a second network
  alias and list those in `AGNES_API_STREAM_UPSTREAM` on the `caddy` service:
  Caddy then sends the MCP transport (`/api/mcp/http`) through that list and
  balances MCP requests and the other api requests on separate counts. Unset
  or empty, nothing changes.
