### Fixed
- **Transferring an agent to another person now changes the owner, removes its webhooks and revokes its agent PATs
  together or not at all.** Before, `POST /api/admin/agents/{agent_id}/transfer-ownership` (also
  `agnes admin agents transfer` and the `admin_agents_transfer` MCP tool) saved the new owner first, so a failure
  during cleanup left the previous owner's webhooks and agent PATs working, and retrying answered `already_owner`
  without finishing the cleanup. A failed transfer now leaves the agent untouched and can be retried.
