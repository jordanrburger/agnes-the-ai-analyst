### Added
- **Agents without the agent builder (rollout switch `agent_builder_retired`, off by default).** It takes
  effect together with agent chat setup (`agent_chat_setup`), which replaces the builder. With both on, + on
  the Agents page creates an agent at once: it opens as New agent, asks for its job and what to check before
  acting, and names itself after the job, with Rename and Undo. A New agent made this way that nobody wrote
  to or set up is removed after 24 hours. The agent panel is where the agent is set up: what it's for and what it answers for, its
  instructions, what it works with (data, skills, connections, Git access, watched artifacts), when it
  runs (schedules and triggers) and where you reach it (team channels, voice calls). Everything else is
  changed by asking the agent in its chat, and old builder links open the agent's chat. The panel's Place
  card is now called Where it belongs, and Admin tools is a row in Works with. Agent templates are gone:
  no template gallery or template pages (template links open Agents), no templates on the empty Agents
  page and no Save as template, in the menu or by asking in chat (`templates_retired`). See
  [Agents](/documentation/agents).

### Fixed
- **An agent's address keeps letters with diacritics.** A name such as "Víkendové pády jobů" now gives the
  address `vikendove-pady-jobu` instead of dropping the accented letters.
- **The template gallery no longer scrolls sideways** when a template's description is long.
- **Adding data or a skill to an agent no longer takes away its other access.** It narrows only that kind;
  an agent that uses all your data or all your plugins keeps its connections, memory and the rest.
