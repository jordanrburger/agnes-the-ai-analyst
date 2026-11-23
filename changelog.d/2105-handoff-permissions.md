### Added
- **See, pre-allow and take back which agents may hand work to which.** With `features.agent_handoffs_enabled`
  on, an agent's panel on the Agents page has a **Hands off to** section: **+** allows one of your agents ahead
  of time, **×** takes it back, and a handoff waiting for you shows as "Wants to hand off to …" with Allow and
  Deny. Also `agnes agent handoff-permission list|allow|revoke`, `GET|POST|DELETE
  /api/v1/agent-handoff-permissions` and the read-only MCP tool `agent_handoff_permissions_list`. A permission
  is dropped when either agent changes owner. See
  [When your agent hands work to another of your agents](/documentation/agent-handoffs).

### Changed
- **Unattended runs hand work only to agents you allowed.** A scheduled, webhook, API or task run that tries
  another agent is refused with `409 handoff_needs_permission`, waits, and asks you, whether agent chains are on
  or off.
- **A shared agent hands work only to its own owner's agents.** With `features.agent_handoff_chains` on, an agent
  someone shared with you can no longer hand work to your own agents or a third person's
  (`403 handoff_agent_not_yours`). Your own agent may still hand work to an agent shared with you: the first time,
  a card names that agent's owner, and "Hands off to" lists and pre-allows such agents with their owner.
- **The permission card names the other owner.** When the receiving agent belongs to someone else, the card says
  they will be able to read the goal.
