### Fixed
- **An agent that calls an Agnes MCP tool wrongly is told how to call it.** An
  argument the tool does not take is refused instead of silently dropped (on
  Agnes tools and on tools of connected sources whose schema is closed), and
  the error lists the arguments the tool takes, marks the required ones and
  suggests the likely intended name (`tool_docs does not take: tool. It takes
  tool_name (required). Did you mean tool_name instead of tool?`). A missing or
  wrongly typed argument gets the same readable message instead of raw
  validation text. A refusal from the server that carried only a code (such as
  `app_quota_exceeded` or `insufficient_level`) now reads as a sentence with
  the code and its fields.
