### Added
- **`agnes agent update` sets where an agent sits.** `--parent-agent` (an agent's id or exact name),
  `--unit "Finance / Treasury"`, `--backup` (a colleague's account id) and `--leads-unit`, each with a
  `--clear-` form, send only the keys you give to `PUT /api/v1/agents/{agent_id}`. Behind the `people`
  rollout switch; only the agent's owner changes them.
