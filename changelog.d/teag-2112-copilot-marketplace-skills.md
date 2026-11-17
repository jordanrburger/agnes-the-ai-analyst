### Fixed
- **Marketplace plugin skills now work in chats on the Copilot engine.** A skill
  from a person's stack, picked in the chat `/` menu, loads and runs in a
  Copilot chat under the same name the menu shows. The menu no longer offers
  plugin commands there, because Copilot loads a plugin's skills only: its
  commands, agents, hooks and MCP servers are not loaded, and the server log
  names each plugin that ships them. Part of the `copilot_conversations`
  rollout; see [Skills and plugins](/documentation/skills-and-plugins).
