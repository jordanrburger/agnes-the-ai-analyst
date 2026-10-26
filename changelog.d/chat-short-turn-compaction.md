### Added
- New rollout switch `mcp_passthrough_cap` (off by default, `/admin/server-config`) with the setting `mcp.passthrough_max_chars` (default 100,000 characters, minimum 1,000): when the switch is on, a tool result from a registered MCP source larger than the setting is shortened, with a note saying so, before it reaches the chat model, on the direct MCP server and on the CLI bridge. A list-shaped result keeps whole items from the head with a count, a list returned both as text and as a wrapping string is handled the same way, and anything else is cut as text. Without it, one oversized result could fill the context of a one-question chat turn and trigger repeated compaction.

### Internal
- The kai-agent chat provider logs the prompt-token size of the last completion each time the engine compacts, and carries the per-compaction sizes in the turn's `run_end` frame as `compaction_prompt_tokens`.
