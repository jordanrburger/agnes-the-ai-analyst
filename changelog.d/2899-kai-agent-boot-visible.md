### Fixed
- **On the kai-agent provider, the chat's wait word now also covers the
  agent starting up.** The sandbox boot of a cold session and the engine's
  per-turn hand-off read "Getting the agent ready…" instead of bare thinking
  dots, then "Thinking…" once the engine hands the turn to the agent. The
  agent builder's preview pane shows the same phases, and names a tool call
  while its arguments are being written ("Running *tool*…"). The provider
  also stopped sending `runner_ready`, which fired before the engine's
  sandbox existed. See `docs/cloud-chat.md` → *Which engine events reach the
  client*.

### Changed
- **The `activity` chat frame gains two kinds**, `starting` and `thinking`,
  beside `tool_input`. Like `tool_input`, they are replayed to a client that
  attaches mid-turn, and the AG-UI stream and Slack drop them.
