### Fixed
- **A restarted api replica no longer draws nearly all new requests.** With
  several api replicas, Caddy now picks one at random for every request it
  forwards to them except the MCP connector's long-lived transport paths
  (`/api/mcp/http`), which still go to the replica with the fewest requests
  in flight. This replaces the least-connections balancing for all api
  proxies described elsewhere in this release. Under that rule the open MCP
  streams decided where every request went, so a replica that had just
  restarted received most of the traffic until its streams came back and
  refused telemetry while it was overloaded. A deployment with a single api
  upstream still sends every request to the same backend with the same retry
  settings.
