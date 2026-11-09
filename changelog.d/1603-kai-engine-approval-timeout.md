### Fixed
- **The kai-agent engine follows `chat.approval_timeout_seconds`** (capped at
  the engine's 5 minutes), and the approval card shows the window that
  actually applies.

### Changed
- **On the kai-agent engine, an expired approval behaves as on the other
  engines** when `features.approval_ask_again` is on: in web chat the turn
  ends with no text from the agent, Slack and Teams get one short sentence,
  and the agent retries only when the person asks.
