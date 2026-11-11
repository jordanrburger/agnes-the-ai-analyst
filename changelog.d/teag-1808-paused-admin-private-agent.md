### Fixed
- **An admin who paused admin mode no longer reads another person's private
  agent.** `GET /api/v1/agents/{id}` and the other routes of an agent (its
  panel, reach, usage and runs, voice and instruction settings) now answer a
  paused admin exactly as they answer anyone else: `404 agent_not_found`
  unless the agent is shared with them, and no management of a system-owned
  profile. Stopping a run follows the same rule: a paused admin stops a run
  they started or a run of their own agent, and gets `404 run_not_found` for
  any other. An admin with admin mode on reaches the agent as before.
