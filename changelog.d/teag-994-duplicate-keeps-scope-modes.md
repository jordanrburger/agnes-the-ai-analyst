### Fixed
- **A duplicated agent keeps its source's "all" scope.** Before, `POST /api/v1/agents/{agent_id}/duplicate` (also
  `agnes agent duplicate` and the `agent_duplicate` MCP tool) always set `plugins_mode`, `connections_mode`,
  `tables_mode` and `memory_mode` to `selected` on the copy, so an agent set to reach all your data, skills,
  connections or memory came out reaching only the items picked on it, and `dropped` did not say so. The copy now
  keeps each mode; `all` on the copy means everything the person who made the copy can access. A token
  limited to the stack surface (a stack personal token or the MCP connector) cannot copy an agent with an `all` mode;
  it gets `403 full_surface_credential_required` naming the modes, as when it sets those modes on create or edit.
- **A duplicated agent copies the plugins its source uses now.** After `agnes agent scope set` or
  `PUT /api/v1/agents/{agent_id}/scope` changed an agent's plugins, a duplicate copied the agent's earlier plugin
  picks instead: it brought back plugins removed from the source and left out plugins added to it, without counting
  them in `dropped`. The copy now takes the source's current plugins, copied where you can use them and counted as
  `skill` otherwise.
