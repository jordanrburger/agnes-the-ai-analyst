### Added

- Agent system prompts can be bound to a file in the instance's Initial Workspace Template repo, so they are edited and reviewed in Git rather than only in the `/agents` builder. While bound, the prompt is read from the repo on every spawn and the agent's owner gets `409 source_owned` on a prompt edit; every other field stays editable. Bind with `PUT /api/admin/agents/{agent_id}/prompt-binding`, unbind with `DELETE`. A bound file that disappears from the repo falls back to the stored prompt rather than leaving the agent without a persona. Requires the Postgres app-state backend.
