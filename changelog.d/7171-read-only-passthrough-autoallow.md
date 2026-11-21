### Added
- **Connected-service tools an admin marked read-only run without an approval
  card** (behind `chat_passthrough_read_only_autoallow`, off by default). In
  chat and in unattended agent-API runs, a call to a passthrough MCP tool whose
  registry row an admin set to read-only on Admin > MCP tools is allowed at
  once and audited as `chat.approval_auto_allowed` with grant key
  `read_only_tool:<tool_id>`. A tool marked read-only only by its own server, a
  name two connections share, a tool on another MCP server and a call that
  shares with everyone or publicly still ask. The agent tool check on the
  Docker engine reports such a tool as not asking.
