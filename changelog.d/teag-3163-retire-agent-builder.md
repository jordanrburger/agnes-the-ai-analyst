### Added
- **Agents without the agent builder (rollout switch `agent_builder_retired`, off by default).** With it on,
  + on the Agents page creates an agent at once, where agent chat setup is on: it opens as New agent, asks
  for its job and what to check before acting, and names itself after the job, with Rename and Undo. A New
  agent nobody wrote to is removed after 24 hours. Its first message offers three templates; a template
  sets the agent's role, instructions, tone and greeting, and proposes its data and schedule as a card to
  apply. The agent panel is where the agent is set up: what it's for and what it answers for, its
  instructions, what it works with (data, skills, connections, Git access, watched artifacts), when it
  runs (schedules and triggers) and where you reach it (team channels, voice calls). Everything else is
  changed by asking the agent in its chat, and old builder links open the agent's chat. The panel's Place
  card is now called Where it belongs, and Admin tools is a row in Works with. Agents have no Save as
  template and templates no Update from agent. See [Agents](/documentation/agents).
- **Apply a template to an agent you own.** `POST /api/v1/agents/{agent_id}/apply-template`,
  `agnes agent apply-template` and the MCP tool `agent_template_apply` give a New agent a template's role,
  instructions, tone and greeting at once; on an agent already set up they, and the template's suggested
  data and schedule, arrive as one settings change you confirm. The template is named by its id or by its exact name.

### Fixed
- **An agent's address keeps letters with diacritics.** A name such as "Víkendové pády jobů" now gives the
  address `vikendove-pady-jobu` instead of dropping the accented letters.
- **The template gallery no longer scrolls sideways** when a template's description is long.
- **Adding data or a skill to an agent no longer takes away its other access.** It narrows only that kind;
  an agent that uses all your data or all your plugins keeps its connections, memory and the rest.
