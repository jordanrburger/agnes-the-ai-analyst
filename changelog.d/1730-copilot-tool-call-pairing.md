### Fixed
- **Copilot chat no longer refuses a repeated or early Agnes tool call.** Two
  calls with the same tool and arguments are now paired with their permission
  checks in the order they started, and a check that arrives before its call's
  start event waits up to two seconds for it. A check that still matches no
  call is refused as before and counted as `unpaired_tool_calls` in the turn's
  Copilot diagnostics.
