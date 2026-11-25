### Changed
- **Agents shared with you are opt-in in the simple Agents list.** The list
  now holds your own agents and only the shared ones you added. **Shared with
  you** at the bottom of the list opens every agent shared with you, with
  **Add** and **Remove**; a listed shared agent has **Remove from your list**
  in its menu. Removing one changes only your list, never the share, and its
  link still works. Shared agents you had already written to stay listed.
  New endpoint `PUT /api/v1/agents/{agent_id}/listing`; `GET
  /api/v1/agents/index` rows carry `listed`. See
  [Agents](/documentation/agents#the-simple-agents-list).
