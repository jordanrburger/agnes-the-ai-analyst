### Fixed
- **Long answers on the kai engine keep following the user's request after the
  conversation is compacted.** Every engine workspace now carries a hook that
  adds the turn's request back, verbatim, right after each compaction, so a run
  no longer forgets its steps, output format or launch values halfway through.
  The same workspace also keeps subagents and shell commands in the foreground,
  so an answer no longer ends while background work it started is still
  running. Both apply under an Initial Workspace Template override too. See
  `docs/cloud-chat.md`.
