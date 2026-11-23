### Fixed
- **A restarted api replica no longer draws nearly all new requests.** With
  several api replicas, Caddy now takes them in turn for every request except
  the MCP connector's long-lived streams, which still go to the replica with
  the fewest requests in flight. Before, the open MCP streams decided where
  every request went, so a replica that had just restarted received most of
  the traffic until its streams came back and refused telemetry while it was
  overloaded. A deployment with a single api upstream behaves as before.
