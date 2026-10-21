### Added
- New setting `mcp.passthrough_max_chars` (off by default; 100,000 characters recommended, editable in `/admin/server-config`): when set, a tool result from a registered MCP source larger than it is shortened, with a note saying so, before it reaches the chat model. A list-shaped result keeps whole items from the head, with the structured content in step, and the note says how many of how many were kept; any other result is cut as text. The same limit now applies to results reaching the model through the CLI, and to large structured content that accompanies a short text. Without a cap, one oversized result could fill the context of a one-question chat turn and trigger repeated compaction.

### Changed
- The note on a shortened passthrough result recommends listing identifiers or names first and requesting detail for the specific ids needed, naming the source's own detail tool when it has one.

### Internal
- The kai-agent chat provider logs the prompt-token size of the last completion each time the engine compacts, and carries the per-compaction sizes in the turn's `run_end` frame as `compaction_prompt_tokens`.
