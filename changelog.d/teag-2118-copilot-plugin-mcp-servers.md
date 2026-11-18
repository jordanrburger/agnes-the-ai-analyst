### Fixed
- **Marketplace plugin MCP servers now work in chats on the Copilot engine.**
  A plugin in a person's stack that ships MCP servers starts them in a Copilot
  chat, as on the Claude Code engine, in fast and routed conversations alike.
  Every call to one of their tools asks for approval first, as it does there.
  The server log and the `chat.harness` hint no longer list MCP servers among
  the plugin parts Copilot does not load. Part of the `copilot_conversations`
  rollout; see [Skills and plugins](/documentation/skills-and-plugins).
