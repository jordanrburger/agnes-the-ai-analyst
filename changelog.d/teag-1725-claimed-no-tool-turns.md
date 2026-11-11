### Fixed
- **Session analysis counts "I have no tool for that" only when the assistant never looked.** The `claimed_no_tool` code now skips a claim made in a turn that searched for tools (`ToolSearch`, including Copilot's `agnes_tools_search`) or hit another error code such as an egress block. It also catches "none of my tools…" and "I can't open that link from here". On the 35 conversations L1 checked it marks 3 instead of 4, and now includes the two where a tool existed but the assistant never searched for it. It is still only counted, never filed.

### Added
- **The failure-signature backfill can check already-analysed conversations again.** `POST /api/jobs` with `{"kind": "session-failure-signatures-backfill", "payload": {"recompute": true}}` rewrites the codes of chat conversations that already have them, with no AI call, so a changed detection rule reaches rows the first backfill filled. It keeps its own progress, separate from the first fill.
