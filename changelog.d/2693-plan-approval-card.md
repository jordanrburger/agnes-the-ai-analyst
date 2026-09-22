### Added
- **The plan an agent asks to leave plan mode with is now shown on the approval
  card.** Web chat renders it as Markdown in a scrollable panel with
  **Approve plan** / **Deny** (no "allow for this session" — the next plan is a
  different plan); the Slack nudge leads with the plan instead of "this command
  needs your approval"; `agnes chat` prints it above an `[a]pprove / [d]eny`
  prompt; and the agent API's `APPROVAL_REQUEST` event carries an optional
  `plan`. Clients tell a plan card from a command card by that field, never by
  the tool name.
