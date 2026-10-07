### Fixed
- **A shared agent no longer shows its owner's runs to the people it is shared
  with.** `GET /api/v1/agents/{slug}/runs` and `GET …/runs/{run_id}` (and
  `agnes agent runs` / `agnes agent run show` and the `agent_runs` /
  `agent_run_get` MCP tools, which call them) returned every run of a shared
  agent to anyone who could chat with it, including the owner's prompts,
  results and errors. The owner still sees every run; anyone else, admins
  included, now sees only the runs they started, and any other run answers
  `404 run_not_found`. `agnes agent runs` on a shared agent with none of
  yours says so, rather than "No runs yet."
- **Only an agent's owner can dismiss its runs that are asking for attention.**
  Someone an agent was shared with could call
  `POST /api/v1/agents/{slug}/runs/{run_id}/acknowledge` on the owner's failed
  or waiting run and clear it from the owner's "needs you" badge, so the owner
  never saw it. The owner's run now answers that caller `404 run_not_found`,
  and a run they started themselves answers
  `403 agent_run_acknowledge_owner_only`. The owner's session, PAT and the
  agent's own PAT work as before. The web app never offered Dismiss on a
  shared agent, so nothing changes there.
