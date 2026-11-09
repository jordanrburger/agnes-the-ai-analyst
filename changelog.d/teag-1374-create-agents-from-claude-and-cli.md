### Added
- **Create and edit agents from Claude and the command line.** Ask Claude to
  create an Agnes agent through your connector, or run `agnes agent create
  "Pipeline Watch"` with your own token: the agent is ready at once, yours, and
  never reaches data, plugins or connections you cannot use. Only the name is
  needed, and even that is optional. `agnes agent update` and the new
  `agent_update` tool change its fields, and `agent_duplicate` now works from
  Claude too. An agent run cannot create or change agents this way, and budget,
  model and access settings stay in the web app. Behind the `agent_chat_setup`
  switch, off by default.
