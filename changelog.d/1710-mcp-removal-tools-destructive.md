### Fixed
- **MCP removal tools are now flagged destructive.** Sixteen tools that delete,
  remove, revoke, unlink or stop something (schedules, library items, artifact
  sharing, pages, assets and links, workflow runs, consents and deputies, data
  app stop, and others) were declared as ordinary edits, so a client that asks
  for confirmation on destructive tools skipped them. They now declare
  `destructiveHint` like the other removal tools.
