### Fixed
- **Corporate memory no longer offers lessons again after a session-analysis
  prompt change.** When conversations are re-extracted at a new signals prompt
  version, a new signal with the same kind and subject (ignoring case and
  spacing) as an already consumed one is stored as consumed and keeps its
  proposal link. A lesson that was already proposed, or rejected, doesn't come
  back as new, and only signals the new prompt finds for the first time reach
  the improvement agent. Each consumed conversation signal now records its own
  consumption and proposal, and a one-time migration backfills that for
  conversations consumed before this release.
