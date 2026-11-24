### Changed
- **An api replica that has just restarted no longer draws every short request
  while the MCP clients of the other replicas stay connected.** Caddy can now
  send long MCP streams through their own list of api replica addresses
  (`AGNES_API_STREAM_UPSTREAM`, one more network alias per replica), so it
  balances streams and short requests on separate counts and keeps choosing
  the replica with the fewest short requests in flight. Unset, the streams
  share the existing list and nothing changes.
