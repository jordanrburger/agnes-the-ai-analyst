### Added
- **An agent run now says why it ended and how often its context was compacted.** Run
  lists and details (`GET /api/v1/agents/{slug}/runs`, the `agent_runs` and
  `agent_run_get` MCP tools, `agnes agent run show`) carry `end_reason` (for example
  `completed`, `background_wait`, `context_exhausted`, `max_turns`, `unknown`),
  `compactions` and a bounded `end_detail`, for both the Claude Code and the kai-agent
  engine. `unknown` is shown whenever the engine gave no clear sign of a normal ending,
  and `compactions` is empty for an engine that does not report it. Postgres app-state
  only; a session purge clears the detail.
