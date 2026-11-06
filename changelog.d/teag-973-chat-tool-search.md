### Added
- **Chat can load tool definitions on demand.** With the `chat_tool_search`
  switch on (off by default), a docker chat sandbox sends the model only the
  names of most MCP tools and the agent loads a tool's full definition with
  tool search when it needs it, so each model call carries fewer input
  tokens. The data tools (`catalog`, `schema`, `describe`, `query`), the
  posting and task tools and any tool an admin lists in
  `chat.tool_search_always_load` stay loaded, and the sandbox prompt tells the
  agent to prefer those data tools over the `agnes` CLI. See
  `docs/feature-flags.md`.
