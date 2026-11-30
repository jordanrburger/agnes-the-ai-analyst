### Added
- **An agent knows what happened to the settings cards it proposed, and can withdraw a card it made
  by mistake (behind `settings_card_outcomes`, off by default).** With the next message you send in
  that chat it is told which cards were applied, declined, undone, failed or expired, wherever they were decided, so
  it no longer calls an applied change waiting or asks you to decline it. A new withdraw action
  (`POST /api/v1/agent-settings-changes/{change_id}/withdraw`, MCP `agent_settings_withdraw`, CLI
  `agnes agent settings-change withdraw`) takes back a pending card from the same chat in the owner's
  live turn; it never applies anything, and the card shows **Withdrawn**. For a pending change the
  agent says only that it waits for your OK on the card. See `docs/feature-flags.md`.
