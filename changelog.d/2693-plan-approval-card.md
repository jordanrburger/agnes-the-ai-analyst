### Added
- **The plan an agent asks to leave plan mode with is now shown on the approval
  card.** Web chat renders it as Markdown in a scrollable panel with
  **Approve plan** / **Deny** (no "allow for this session" — the next plan is a
  different plan); the Slack nudge leads with the plan instead of "this command
  needs your approval"; `agnes chat` prints it above an `[a]pprove / [d]eny`
  prompt; and the agent API's `APPROVAL_REQUEST` event carries an optional
  `plan`. Clients tell a plan card from a command card by that field, never by
  the tool name — which is also how the `kai-agent` engine provider now draws
  the same card: it lifts the plan out of the tool arguments it already
  captures, instead of showing 2 000 characters of serialised JSON, and never
  remembers a plan approval for the session.
