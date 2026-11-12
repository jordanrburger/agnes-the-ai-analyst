### Fixed
- **A duplicated agent keeps its source's "all" scope.** Before, `POST /api/v1/agents/{agent_id}/duplicate` (also
  `agnes agent duplicate` and the `agent_duplicate` MCP tool) always set `plugins_mode`, `connections_mode`,
  `tables_mode` and `memory_mode` to `selected` on the copy, so an agent set to reach all your data, skills,
  connections or memory came out reaching only the items picked on it, and `dropped` did not say so. The copy now
  keeps each mode; `all` on the copy means everything the person who made the copy can access.
