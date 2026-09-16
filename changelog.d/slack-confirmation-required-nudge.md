### Fixed
- A chat turn that hit the per-turn tool-call budget (default 50) used to
  stall silently forever on any surface without a live web browser attached
  (Slack, or any other bot/relay sink) — the resume note only ever rendered
  in the web UI. The originating Slack thread now gets a visible message
  ("This task needs more tool calls than the default per-turn budget (50) —
  reply `continue` to keep going.") whenever no live web client is already
  showing it.
