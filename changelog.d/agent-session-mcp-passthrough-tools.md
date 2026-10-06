### Fixed
- **A shared agent, or an agent with a narrowed scope, now gets its MCP server
  tools in chat.** A person chatting with an agent someone shared with them, or
  with any agent whose data, plugins, connections or memory are narrowed to a
  selection, saw none of the tools of the MCP servers the agent may use: the
  chat engine reached those tools with a session token that names no user, so
  every tool was filtered out. The tools are now listed and called with the
  agent's own authority (its owner's grants narrowed to the agent's scope),
  the same authority every other tool in that session already used.
- **MCP tool calls made in an agent's chat are audited under the agent's
  owner.** The `mcp.tool_call` rows of such a session used to name a
  synthetic `agent-session:<id>` user that matches no account; they now carry
  the owner, as REST calls by the same agent already did. An MCP server an
  admin disables also disappears from that chat's tool list straight away.
- **A deactivated account can no longer use MCP server tools with an MCP
  token issued before the deactivation.** The tool list and every tool call
  now check that the account is still active, rather than trusting the token
  until it expires.
- **A shared agent no longer lends its owner's personal logins.** Someone
  chatting with an agent shared with them sees none of the tools of an MCP
  server that signs in with each person's own login (`per_user` or OAuth),
  and a call to one is refused, unless the agent holds a credential of its
  own for that server. The owner keeps those tools in their own chats with
  the agent; servers with a shared login are unaffected.
