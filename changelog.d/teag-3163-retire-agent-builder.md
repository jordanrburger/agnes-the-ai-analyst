### Added
- **Agents without the agent builder (rollout switch `agent_builder_retired`, off by default).** With it on,
  + on the Agents page creates an agent at once, where agent chat setup is on: it opens as New agent, asks
  for its job and what to check before acting, and names itself after the job, with Rename and Undo. A New
  agent nobody wrote to is removed after 24 hours. Its first message offers three templates; a template
  sets the agent's role, instructions, tone and greeting, and proposes its data and schedule as a card to
  apply. The agent panel edits the agent's name, adds and edits schedules, and adds data or files. An
  Advanced settings page holds every other setting the builder had, without the builder's chat, Preview
  or Save, and old builder links open it. See [Agents](/documentation/agents).
- **Apply a template to an agent you own.** `POST /api/v1/agents/{agent_id}/apply-template`,
  `agnes agent apply-template` and the MCP tool `agent_template_apply` give a New agent a template's role,
  instructions, tone and greeting at once; on an agent already set up they, and the template's suggested
  data and schedule, arrive as one settings change you confirm.
