### Changed

- The admin session transcript viewer (`/admin/sessions/<user>/<file>`) is now organised by turn. Each user message heads a collapsible turn showing its prompt, reply preview, models, tokens, cost and wall time, plus a waterfall of its steps; a mini timeline across turns sits in the header. Tool inputs and outputs render as readable JSON trees, tables (CSV, including CSV fields inside tool results) or markdown, each with a Raw toggle and copy. Every item has an Attributes drawer (model, stop reason, token breakdown, ids, durations), and the header shows session id, working directory, git branch and CLI version. Failed tool calls are marked red on the card, the output, the waterfall and the turn header. The All / Conversation / Tools filter is replaced by a "Hide tool calls" toggle that collapses tool runs to a pill (`?tools=hidden`; old `?view=` links still resolve).
- The transcript API (`GET /api/admin/sessions/{username}/{session_file}/transcript`) adds `session_meta` and `turn_costs`, and each event now carries its line's metadata (`model`, `message_id`, `stop_reason`, `usage` once per message, `parent_uuid`, `is_sidechain`, `is_meta`, `duration_ms`). Existing keys are unchanged.

### Fixed

- The session transcript's token total no longer double-counts an assistant message that Claude Code wrote over several JSONL lines (each line repeats the message's usage); usage now counts once per message id.
