### Fixed
- **Admins can now see when Copilot chat refuses a tool call.** With
  `copilot_conversations` on, every call the Copilot pre-tool policy refuses
  (a tool not authorized for the session, a call it cannot pair with its
  registered execution, a subagent's `disallowedTools`, a plugin hook, the
  approval gate, the tool budget and the other refusals) writes one
  `chat.tool_denied` audit row with the conversation, run and turn, the tool
  name and a fixed reason class, never the arguments, up to 100 rows per
  turn. Count them per day in
  the Activity Center with the action filter `chat.tool_denied`, or
  `agnes admin activity --action chat.tool_denied --since 24h`. A turn's
  Copilot diagnostics on its run now keep `unpaired_tool_calls` and a new
  `tool_denials` count, which were dropped before.
