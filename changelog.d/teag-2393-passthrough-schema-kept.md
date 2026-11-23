### Fixed
- A connected MCP source's tool stored without an input schema forwards the agent's arguments to the source instead of dropping them, over HTTP and over the stdio `agnes mcp` server, and agents see it as accepting arguments. `agnes admin mcp source register-suggested` restores the schema of a registered tool that has none.
