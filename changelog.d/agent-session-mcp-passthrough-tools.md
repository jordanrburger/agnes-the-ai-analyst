### Fixed
- **A shared agent, or an agent with a narrowed scope, now gets its MCP server
  tools in chat.** A person chatting with an agent someone shared with them, or
  with any agent whose data, plugins, connections or memory are narrowed to a
  selection, saw none of the tools of the MCP servers the agent may use: the
  chat engine reached those tools with a session token that names no user, so
  every tool was filtered out. The tools are now listed and called with the
  agent's own authority (its owner's grants narrowed to the agent's scope),
  the same authority every other tool in that session already used.
