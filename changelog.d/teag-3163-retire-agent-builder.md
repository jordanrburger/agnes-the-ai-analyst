### Added
- **Agents without the agent builder (rollout switch `agent_builder_retired`, off by default).** With it on,
  + on the Agents page creates an agent at once, where agent chat setup is on: it opens as New agent, asks
  for its job and what to check before acting, and names itself after the job, with Rename and Undo. A New
  agent nobody wrote to is removed after 24 hours. Its first message offers three templates; a template
  sets the agent's role, instructions, tone and greeting, and proposes its data and schedule as a card to
  apply. The agent panel edits the agent's name, adds and edits schedules, and adds data or files, a
  skill or a connection. An Advanced settings page holds the rest in five groups (how it talks, where it
  works, what it may do on its own, limits, for developers), without the builder's chat, Preview or Save,
  and old builder links open it. See [Agents](/documentation/agents).
- **Apply a template to an agent you own.** `POST /api/v1/agents/{agent_id}/apply-template`,
  `agnes agent apply-template` and the MCP tool `agent_template_apply` give a New agent a template's role,
  instructions, tone and greeting at once; on an agent already set up they, and the template's suggested
  data and schedule, arrive as one settings change you confirm. The template is named by its id or by its exact name.

### Fixed
- **An agent's address keeps letters with diacritics.** A name such as "Víkendové pády jobů" now gives the
  address `vikendove-pady-jobu` instead of dropping the accented letters.
- **The template gallery no longer scrolls sideways** when a template's description is long.
