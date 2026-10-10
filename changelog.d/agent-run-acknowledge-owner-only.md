### Fixed
- **Only an agent's owner can dismiss its runs that are asking for attention.**
  Someone an agent was shared with could call
  `POST /api/v1/agents/{slug}/runs/{run_id}/acknowledge` on the owner's failed
  or waiting run and clear it from the owner's "needs you" badge, so the owner
  never saw it. A run they started themselves now answers
  `403 agent_run_acknowledge_owner_only`, and any other run
  `404 run_not_found`. The owner's session, PAT and the agent's own PAT work
  as before. The web app never offered Dismiss on a shared agent, so nothing
  changes there.
