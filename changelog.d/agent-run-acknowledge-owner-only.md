### Fixed
- **Only an agent's owner can dismiss its runs that are asking for attention.**
  Someone an agent was shared with, admins included, could call
  `POST /api/v1/agents/{slug}/runs/{run_id}/acknowledge` on the owner's failed
  or waiting run and clear it from the owner's "needs you" badge, so the owner
  never saw it. That call now answers `403 agent_run_acknowledge_owner_only`
  for anyone but the owner (their session or PAT, or the agent's own PAT). The
  web app never offered Dismiss on a shared agent, so nothing changes there.
