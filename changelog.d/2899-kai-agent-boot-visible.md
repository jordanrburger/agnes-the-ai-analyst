### Fixed
- **On the kai-agent provider, chat now says what the agent is doing in its
  silent stretches.** The sandbox boot of a cold session and the engine's
  per-turn hand-off read "Getting the agent ready…". The model writing a long
  tool call (a SQL query can take 10–20 seconds) reads "Preparing *tool*…",
  also under an answer that has already started streaming. Both show on
  `/chat` and in the agent builder's preview pane; they used to show bare
  thinking dots or a frozen caret. The provider also stopped sending
  `runner_ready`, which fired before the engine's sandbox existed. See
  `docs/cloud-chat.md` → *Which engine events reach the client*.

### Added
- **A `status` chat frame** carries the agent's phase during a turn: `kind`
  is `starting`, `thinking` or `tool_input` (with `tool`). The kai-agent
  provider sends it; the AG-UI stream and Slack drop it. It is transient and
  not replayed to a client that attaches later.
