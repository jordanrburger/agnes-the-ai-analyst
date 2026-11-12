# /admin/sessions/{username}/{session_file} feature parity: Jinja → React

Rows the React port left open after the flip (#4296 listed them as "Gaps against the Jinja head"),
restored from the deleted `session_transcript.js` (removed in 8e86f26be8). Applies decision D10
and is tracked in keboola/agnes-the-ai-analyst#3132 (parity audit 2026-11-02, row U1).

- [x] "↡ Next error (N)" cycles through the failed calls, opening a collapsed turn or tool run first — `nextErrBtn`, `revealCard` (React: `TranscriptView` Next error, `errorEventKeys`, `locateEvent`)
- [x] `#ev-N` permalinks: every event's card is addressable and `/admin/sessions/…#ev-12` scrolls to it on load and on `hashchange`; a result's index lands on its call — `followHash`, `cardByIdx` (React: `id="ev-N"` on each card, `locateEvent`)
- [x] Per-block Pretty/Raw switch and Copy on a tool's input and output — `block()` (React: `Payload`)
- [x] Attributes drawer: uuid, tool_use_id, duration, tokens, model — `attrsDrawer` (React: `Attributes`, a fold under each tool call)
- [x] Turn timeline (span waterfall) and JSON-tree / CSV payload views — `renderTimeline`, `renderWaterfall`, `computeWaterfall`, `renderJsonTree`, `renderTable`, `classifyContent` (React: `TranscriptTimeline`, `TurnWaterfall`, `computeWaterfall`, `TranscriptPayload` Tree / Table modes, `JsonTree`, `classifyPayload`)
