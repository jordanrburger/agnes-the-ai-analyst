### Added
- **Cowork sessions can arrive over session telemetry.** With the new rollout
  switch `cowork_telemetry_ingest` on (Instance settings → Session telemetry →
  Accept Cowork sessions over telemetry; off by default), OTLP logs that a
  Claude organization's Cowork monitoring sends with `service.name` `cowork`
  are stored as Cowork sessions: prompts, answers, token usage, tool calls and
  rejected tool calls. They are attributed like Claude Code sessions (the
  token's account, or for a shared token `agnes.user`, then the Claude account
  e-mail) and pass the same sensitivity rating before anyone else sees them.
  With the switch off, Cowork exports are dropped as before. See
  [Sending your Claude Code and Codex sessions](/documentation/session-telemetry).

### Internal
- The clients whose sessions the telemetry ingest stores are listed once
  (`src/session_telemetry/clients.py`) and read by the sensitivity gate, the
  rating job and the session purge, so a new client cannot be left out of one.
