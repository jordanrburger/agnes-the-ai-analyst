### Removed
- **The simple Agents list shows every agent shared with you again.** Shared
  agents are no longer opt-in there: the **Shared with you** row and dialog,
  and **Add to your list** / **Remove from your list**, are gone, and the
  `PUT /api/v1/agents/{agent_id}/listing` endpoint and the `listed` and
  `listing_available` fields of `GET /api/v1/agents/index` are removed. Who an
  agent is shared with does not change.
