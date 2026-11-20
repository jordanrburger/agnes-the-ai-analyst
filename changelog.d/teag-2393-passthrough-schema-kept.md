### Fixed
- A connected MCP source's tool stored without an input schema forwards the agent's arguments to the source instead of dropping them, and agents see it as accepting arguments. Re-registering a tool no longer erases its stored schema, and `agnes admin mcp source register-suggested` restores the schema of a registered tool that has none.
