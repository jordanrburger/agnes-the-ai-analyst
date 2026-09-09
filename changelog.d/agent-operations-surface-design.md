### Internal
- **Design proposal for an agent operations surface.**
  `docs/superpowers/specs/2026-09-09-agent-operations-surface-design.md`
  proposes `agent_runs` as the single record of an agent execution (whatever
  triggered it) and derives the rest from it: pinned agents in the rail with
  an attention badge, an `/agents/<slug>` operations page with a run history,
  persisting the owner question a `Surface.API` run currently auto-dismisses,
  HMAC-signed inbound triggers, a three-tier authority ladder
  (propose / own / admin-granted capability) in place of agent admin rights,
  and the async MCP/CLI run tools. A static HTML mock of the rail zone and the
  `/agents/<slug>` page ships beside it. Docs only — no code change.
