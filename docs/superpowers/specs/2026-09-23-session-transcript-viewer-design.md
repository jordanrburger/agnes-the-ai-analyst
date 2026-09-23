# Session transcript viewer — readable, turn-based, metadata-rich

Status: design, approved in conversation 2026-09-23 (viewer only).
Page: `/admin/sessions/{username}/{session_file}` — `app/web/templates/admin_session_detail.html`,
data from `GET /api/admin/sessions/{username}/{session_file}/transcript` (`app/api/admin_sessions.py`).

## Goal

Make a session transcript as easy to read as a trace explorer (LangSmith-style):
turns as the organising unit with a per-turn waterfall, readable inputs and
outputs, failures that stand out, and the per-message metadata the JSONL already
carries. One PR, no schema change.

## Non-goals

- **System prompt.** Claude Code session files don't contain it, and web-chat
  sessions don't persist it. Capturing it at the secret broker (dedup table
  keyed by sha256 + `llm_calls.system_prompt_sha256`) is a possible follow-up,
  explicitly out of scope here.
- Timing enrichment for chat-exported sessions from `llm_calls.latency_ms`
  (chat exports stamp one timestamp per message, so their step durations are 0).
  Those sessions render the waterfall in sequence mode (below).
- Changes to the sessions list page, the session-analysis page, or the JSONL
  export format.

## Current state (what changes)

- `_render_transcript` (`admin_sessions.py` ~L1433) keeps only `user`/`assistant`
  lines and emits `text` / `tool_use` / `tool_result` events with `ts` + `uuid`.
  Everything else on the line is dropped.
- The template's inline IIFE pairs calls with results (`buildCards`) and renders
  every body as `<pre>` text / `JSON.stringify`. There are three filters,
  All / Conversation / Tools, driven by `?view=`.

## Design

### 1. Server: pass through metadata (serializer only)

`_render_transcript` adds, on each event, the fields of its source line when present:

- assistant events: `model`, `message_id`, `stop_reason`, `usage`
  (`input`, `output`, `cache_read`, `cache_creation`). Usage is attached **once
  per source line**, to the first event emitted from that line, so summing it
  client-side never double-counts a line that produced several events.
- all events: `parent_uuid`, `is_sidechain`.
- tool_result events: `duration_ms` from the line's `toolUseResult.durationMs`
  when it is a number.

The response gains a `session_meta` object, taken from the first line that
carries each field: `session_id` (`sessionId`), `cwd`, `git_branch` (`gitBranch`),
`cli_version` (`version`), plus `models` (the distinct assistant models, in order
of first use). Missing fields are omitted, never null-filled. Existing response
keys (`summary`, `tokens`, `counts`, `events`, `freshness`) are unchanged.

All new values are copied as data and rendered with `textContent` / escaped. The
file is admin-uploaded but still untrusted.

### 2. Client: code move

The inline IIFE moves to `app/web/static/js/session_transcript.js` (the template keeps
only the shell, CSS in `{% block head_extra %}`, and the script tag). Pure helpers
are exported on a namespace object so the node behaviour tests can load the
file directly: `buildCards`, `buildTurns`, `classifyContent`, `parseCsv`,
`computeWaterfall`.

### 3. Turns

`buildTurns(cards)` starts a new turn at each **user text** card. A turn contains
that card and every card after it, up to the next user text card. Cards before
the first user message form a turn 0 labelled "Session start", which is shown only
if it has any cards. Tool results never start a turn.

Turn header (collapsible; expanded by default, "Collapse all" / "Expand all"
in the toolbar):

- `Turn N`, the user prompt (first ~2 lines), and a preview of the final assistant
  text card (first ~2 lines);
- chips: model(s), tokens `in / out` with cache read/write in a tooltip, cost
  (see below), wall time (last event ts − first event ts, omitted if ≤ 0), tool
  count, and an error-count badge (red) when > 0.

Cost: the client does not price tokens. Instead the server computes each turn's
cost with `src/llm_pricing` and returns it in a `turn_costs` array, keyed by the
uuid of the turn's first user event. The turn boundary rule is duplicated in a
small server helper that mirrors `buildTurns`'s rule (user text line starts a
turn), and a test asserts the two agree on a fixture. If the pricing helper
can't price a model, no cost chip is shown.

### 4. Waterfall

Each turn body starts with a waterfall, one row per card:

- Row label: role icon + tool name, or "assistant" / "user".
- **Timed mode** (the turn has a positive wall time): bar offset = card start −
  turn start, and bar width = card duration. For a tool card the duration is
  `duration_ms` if present, otherwise result ts − call ts. For an assistant text
  card it is ts − previous card's end, floored at 0. Zero-width bars get a
  2px minimum. There is an axis with 4 ticks formatted like `12.8s` / `1.1m`.
- **Sequence mode** (wall time ≤ 0, e.g. chat exports): equal-width steps in
  order, and the axis is replaced by the label "timing not recorded".
- Colours: assistant blue, tool amber, user purple, error red (`--ds-*` tokens
  only). Clicking a row scrolls to the card and flashes it. The waterfall
  collapses with its turn.

The session header gets a one-line mini timeline, one segment per turn
proportional to its wall time (equal widths in sequence mode), with error turns
marked red. Clicking a segment jumps to that turn.

### 5. Readable content

`classifyContent(text)` picks a renderer:

1. **JSON:** the trimmed text parses as an object or array. Rendered as a
   collapsible tree (keys, typed values, nodes collapsed past depth 2). If
   the JSON is an object with a string field matching `/csv/i` that parses as
   CSV, that field is rendered as a table inside the tree.
2. **CSV/TSV:** ≥ 2 lines, a consistent delimiter count ≥ 1, first row usable as
   a header. Rendered as a table capped at 200 rows, with a "showing 200 of N" note.
3. **Markdown:** there are headings, lists, fences, tables or links. Rendered via
   `renderMarkdownSafe` (never raw `marked.parse`).
4. **Text:** everything else, rendered as `<pre>`.

Assistant and user text cards use the same classifier, so markdown replies render
as markdown.

Tool **input** renders as a key/value list. String values longer than 80 chars, or
under keys like `sql`, `query`, `sql_query`, `command`, `code`, `content`,
`new_string`, `old_string` or `prompt`, render as code blocks with preserved
whitespace. Nested objects render with the JSON tree.

Every input and output block has a **Raw** toggle, which shows the original
`<pre>` text, and a copy button. The existing max-height + Expand/Collapse
behaviour stays for long blocks.

### 6. Attributes drawer

Each card gets an "Attributes" disclosure (closed by default) listing whatever
exists for it: model, stop_reason, token breakdown, message id, uuid, parent
uuid, sidechain, tool_use_id, duration. Sections follow the trace-explorer layout:
Metadata / Tokens / Model. Empty sections are hidden.

### 7. Errors

Failed tool calls (`is_error`):

- card: red left border and an error chip (existing);
- output block: red-tinted background, labelled "Tool output (error)";
- waterfall bar: red; turn header: error badge; mini timeline: red segment.

"Next error" stays and, if the target's turn is collapsed, expands it first.
Calls with no result keep their existing `no result` chip.

### 8. Hide tool calls

The All / Conversation / Tools segmented control is replaced by a single
**"Hide tool calls"** toggle, persisted as `?tools=hidden`. When the toggle is on,
each consecutive run of tool cards in a turn collapses to one pill, e.g. "4 tool
calls · 1 failed". The pill is red when the run has a failure, and clicking it
expands just that run. Legacy links: `?view=conversation` maps to hidden, while
`?view=tools` and `?view=all` map to shown. `#ev-N` permalinks and "Next error"
reveal their target's run if it is hidden.

## Error handling

- Missing or odd metadata: the field is omitted. The UI never renders
  "undefined" or "null".
- The classifier is defensive: a parse failure falls through to the next
  renderer, and the Raw view is always available.
- Very large outputs: detection runs only on the first 256 KiB. Above that
  the block renders as text with Raw/Expand.

## Testing

- `tests/test_admin_sessions_transcript.py`:
  - new event fields are passed through
  - usage is attached once per line
  - `session_meta` extraction, including absent fields
  - `duration_ms` is ignored when it isn't a number
  - `turn_costs` for a two-turn fixture, and for an unpriceable model
- `tests/test_session_transcript_grouping_behavior.py` (node):
  - repointed to `app/web/static/js/session_transcript.js`, existing `buildCards`
    cases kept
  - new cases for `buildTurns` (turn 0, tool results don't start turns),
    `computeWaterfall` (timed and sequence modes, the `duration_ms`
    preference), `classifyContent` (JSON / CSV / MCP csv_data / markdown /
    text / oversized) and `parseCsv`
  - the server/client turn-boundary agreement check
- `tests/test_session_transcript_tool_pairing.py`: source assertions updated for
  the moved JS and the removed segmented control. Legacy `?view=` mapping is
  asserted.
- Design-system contract (`tests/test_design_system_contract.py`) passes: no raw
  hex, `--ds-*` tokens only, page CSS in `head_extra`.
- Manual check in the Browser pane against a local instance, using a Claude
  Code session with real timestamps and an exported chat session.

## Delivery

One PR. It includes a `changelog.d/` fragment (`### Changed`), and there's no
migration. Follow-up candidates, not filed: system-prompt capture at the broker,
and `llm_calls` timing for chat sessions.
