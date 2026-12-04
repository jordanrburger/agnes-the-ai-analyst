### Fixed
- **Changing an MCP source's URL, or switching it from OAuth back to a
  token, removes every agent's own credential for that source.** An agent's
  credential stayed on file after a URL change and was sent to the new
  address, and one left over from before a switch to OAuth became usable
  again after the switch back. The removal now commits together with the
  source change, and a credential being stored at that moment is either
  removed with it or refused with `409 mcp_source_changed`. The agent's
  owner sets a new credential afterwards; the `mcp_source.update` audit row
  lists `agent_credentials` in `purged_kinds`.
- **A personal token or a shared secret saved at the moment an admin
  changes the source's address is no longer kept for the new address.** The
  save answers `409 mcp_source_changed` and stores nothing. On Postgres all
  stored credentials of a source (shared, personal, OAuth and agents' own)
  are now discarded in the same transaction as the change, so an update that
  fails discards nothing.
- **Updating an MCP source that was deleted in the meantime answers
  `404 mcp_source_not_found`** instead of creating it again, and two
  overlapping updates of one source no longer undo each other: the later one
  answers `409 mcp_source_changed` and writes nothing.
