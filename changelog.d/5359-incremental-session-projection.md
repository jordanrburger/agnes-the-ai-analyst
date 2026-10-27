### Added
- **Long telemetry sessions project in a fraction of the time, behind the `session_projection_incremental`
  switch (off by default).** The worker job that turns a live Claude Code or Codex session into its usage
  rows re-reads only the events from 15 minutes (of event time) before the newest one it already projected,
  instead of the whole session on every batch, and leaves the same `usage_turns`, `usage_turn_days`,
  `usage_events` and `usage_session_summary` rows a full projection writes. It falls back to the full
  projection whenever it cannot prove that (a change before the checkpoint, an owner, session file,
  processor version or marketplace change, a merged upload), and each job result names the path it took
  (`projection`) and why (`fallback`). See `docs/feature-flags.md`.

### Fixed
- **A telemetry batch that only re-times existing events now re-projects the session.** Moving a reply or a
  tool result to its request's time changed the session without bumping its revision, so the usage rows kept
  the old time until the next batch.
