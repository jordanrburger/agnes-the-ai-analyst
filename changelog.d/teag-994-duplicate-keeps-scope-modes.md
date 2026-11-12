### Fixed
- **A duplicated agent keeps its source's "all" scope.** Before, `POST /api/v1/agents/{agent_id}/duplicate` (also
  `agnes agent duplicate` and the `agent_duplicate` MCP tool) always set `plugins_mode`, `connections_mode`,
  `tables_mode` and `memory_mode` to `selected` on the copy, so an agent set to reach all your data, skills,
  connections or memory came out reaching only the items picked on it, and `dropped` did not say so. The copy now
  keeps each mode; `all` on the copy means everything the person who made the copy can access. A token
  limited to the stack surface (a stack personal token or the MCP connector) cannot copy an agent with an `all` mode;
  it gets `403 full_surface_credential_required` naming the modes, as when it sets those modes on create or edit.
- **A duplicated agent keeps plugins picked through the agent's scope.** Plugins set with `agnes agent scope set`
  or `PUT /api/v1/agents/{agent_id}/scope` were not copied and not counted in `dropped`; they are now copied where
  you can use them and counted as `skill` otherwise.
