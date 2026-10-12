### Added
- An agent can carry an action policy (the MCP tools it may call and fixed or allowed argument values such as a destination channel), set with `agnes agent action-policy` or the `action_policy` field of the agent API. It is enforced when tools are listed and again, with the full arguments, right before a call is forwarded.

### Internal
- Action mode: a server-marked session that can only call its agent's policy tools, runs in a fresh workspace with no built-in tools, memories, plugins or extra MCP servers, and always signs in with the account of the person who started it. Nothing starts such a session yet.
