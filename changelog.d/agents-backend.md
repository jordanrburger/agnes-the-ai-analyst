### Added
- **Agent templates have their own API.** `GET /api/v1/agent-templates`,
  `POST /api/v1/agents/{id}/template`, `PATCH`/`DELETE
  /api/v1/agent-templates/{id}` and `POST
  /api/v1/agent-templates/{id}/update-from-agent`, with `agnes agent …`
  commands and MCP tools. Twelve built-in templates ship with every instance,
  and sharing a template with a group or everyone waits for an admin's
  approval, like an agent share.
- **Admins can transfer an agent to someone else**
  (`agnes admin agents transfer`, Admin › Agents). Schedules, memories, run
  history and sharing move with it.
- **Duplicate an agent** through the API; a copy of an agent shared with you
  keeps only what you can reach and names what was left out in
  `dropped_items`.
- **Each scheduled run ends with a short report** (`report_kind`: none,
  findings, question or problem, and a one-line `report_headline`), and
  `GET /api/chat/agents/{agent_ref}/runs` and `/runs/{run_id}` return runs as
  result cards. A stuck run can be dismissed without hiding how it ends.
- New agents get an avatar colour their owner uses least.

### Changed
- **Only a ready agent can be shared**, and marking an agent ready needs a
  name and a role or instructions on the server too
  (`400 agent_not_ready_to_publish`); a shared agent can't go back to draft
  (`409 agent_is_shared`). A group an admin added to someone else's agent stays
  locked for its owner, and a declined share keeps the admin's reason.
- **Admin › Agents** reads each agent's status, reach and sharing with the
  same words as the agent pages, explains why an agent failed, offers
  **Transfer ownership…**, and Requests counts agent and template share
  requests together, naming the people a group would give access to.

### Removed
- **BREAKING:** `POST /api/chat/agents/{agent_ref}/conversation/fresh` and
  `/conversation/restore`, `agnes chat fresh` and the
  `agent_conversation_fresh` MCP tool are removed: an agent's conversation is
  created by your first message and never replaced.
- **BREAKING:** `GET /api/v1/agents/index` no longer returns `owner_health`.

### Internal
- Migrations `0354_agent_run_report` and `0355_agent_runs_stuck_dismissed`,
  with repair records in `migrations/renumbered/` for dev databases that ran
  the redesign branch's earlier ids.
