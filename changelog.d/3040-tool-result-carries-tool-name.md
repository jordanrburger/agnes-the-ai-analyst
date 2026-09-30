### Changed
- **A `tool_result` chat frame now names its tool.** The `tool` field used to
  repeat the tool-use id (already carried by `tool_use_id`), so a result could
  not say which tool it answered. Both the native runner and the `kai-agent`
  provider now put the tool name there — the same value as the paired
  `tool_call` — and the agent API's `TOOL_CALL_END` event gains an optional
  `name`, so a client that joined mid-turn no longer has to remember the
  matching `TOOL_CALL_START`. The web chat pairs calls on `tool_use_id` alone
  (and still recognizes a preview-tool result replayed from before this change). A result whose
  call the runner never saw (a resumed session) omits `tool` instead of
  carrying the id.
