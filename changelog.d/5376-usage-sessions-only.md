### Changed
- **"Everyone sees everyone's usage" now shares only the session list, without
  private sessions.** With the `features.usage_visible_to_everyone` switch on,
  every signed-in person reads other people's rows of `agnes_sessions` only (who,
  when each session started and ended, activity counts, the main model and
  tokens), and never a session its owner marked private with `/agnes-private` or
  `agnes mark-private`. `agnes_telemetry` (working directories, the text of an
  accepted next-action suggestion, tool and MCP names), `agnes_turns` and
  `agnes_llm_calls` (per-call costs) go back to each person's own rows; admins
  read as before. Applies to `agnes query`, the MCP `query` tool, `/api/query`,
  its dry run and the table sample. See `docs/feature-flags.md`.
