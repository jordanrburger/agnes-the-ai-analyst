### Fixed
- **On the kai-agent provider, chat now says what the agent is doing while
  no text streams.** The sandbox boot of a cold session and the engine's turn
  preparation read "Starting the agent…", and the model writing a long tool
  call (a SQL query can take 10–20 seconds) reads "Preparing *tool*…", on
  `/chat` and in the agent builder's preview pane. Both used to show the bare
  thinking dots. The provider also stopped sending `runner_ready`, which fired
  before the engine's sandbox existed. See `docs/cloud-chat.md` → *Which
  engine events reach the client*.

### Added
- **A `status` chat frame** carries the agent's phase during a turn: `kind`
  is `starting`, `thinking` or `tool_input` (with `tool`). The kai-agent
  provider sends it; the AG-UI stream and Slack drop it. It is transient and
  not replayed to a client that attaches later.
