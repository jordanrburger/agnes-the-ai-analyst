### Fixed
- **A conversation that runs without an agent profile can now be resumed
  through the v1 session API.** Its creator can stream a turn, read the
  history, cancel, delete and list artifacts on `/api/v1/sessions/{id}*`,
  where every one of those routes previously answered `404` — the case that
  made Slack DMs and older web conversations visible in `agnes chat
  sessions` but impossible to open. Everyone else still gets the same `404` a
  nonexistent id gets; co-sessions and agent tokens stay out; a memory write
  answers `409 no_agent`.
- **Deleting a session now harvests its output files the same way the end of
  a turn does** — attributed to whoever created the session (previously the
  agent's owner, which mis-filed files on a shared agent), reading an
  engine-backed sandbox through the engine adapter instead of skipping it,
  and honoring what the session has already harvested.
- **Two harvests of the same session can no longer file the same deliverable
  twice.** A delete arriving while the turn-end harvest was still running — or
  a one-shot `responses` run, whose completion harvests on its own path — let
  both list the session's outputs before either recorded anything, so every
  file was stored, and counted against the session's file budget, twice.
- **Deleting a session from a replica that is not hosting it no longer loses
  its output files.** The teardown was forwarded to the replica that owns the
  sandbox, but the harvest was not, so anything the session had produced
  since its last turn was destroyed with the sandbox. The owning replica now
  harvests before it tears the sandbox down.
