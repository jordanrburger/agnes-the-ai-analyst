### Fixed
- **Changing an MCP source's URL, or switching it from OAuth back to a
  token, removes every agent's own credential for that source.** An agent's
  credential stayed on file after a URL change and was sent to the new
  address, and one left over from before a switch to OAuth became usable
  again after the switch back. The removal now commits together with the
  source change, and a credential being stored at that moment is either
  removed with it or checked against the new configuration. The agent's
  owner sets a new credential afterwards; the `mcp_source.update` audit row
  lists `agent_credentials` in `purged_kinds`.
- **Updating an MCP source that was deleted in the meantime answers
  `404 mcp_source_not_found`** instead of creating it again.
