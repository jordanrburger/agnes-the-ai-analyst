### Changed
- **An api replica that has just restarted no longer draws nearly every short
  request while the MCP clients of the other replicas stay connected.** Caddy
  can now send the MCP transport (`/api/mcp/http`) through its own list of
  api replica addresses (`AGNES_API_STREAM_UPSTREAM`, one more network alias
  per replica), so it balances MCP requests and the other requests on
  separate counts and keeps choosing the replica with the fewest requests in
  flight for each. Unset, nothing changes.
