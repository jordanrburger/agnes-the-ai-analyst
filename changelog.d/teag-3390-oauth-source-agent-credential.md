### Fixed
- **An agent on a connection that was switched to OAuth uses its owner's
  sign-in again.** A credential the agent had of its own from before the
  switch was still sent in place of the owner's OAuth sign-in, so every call
  failed with "sign-in rejected (HTTP 401)" and reconnecting did not help. An
  OAuth source is now always called with the person's own sign-in.
- **Switching an MCP source to or from OAuth, changing its URL or deleting it
  removes every agent's own credential for that source**, as it already did
  for the shared and personal ones, so a token is never sent to an address
  that did not issue it. The `mcp_source.update` audit row lists
  `agent_credentials` in `purged_kinds` when any were removed.
