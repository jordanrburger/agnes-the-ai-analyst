### Added
- **Admins can merge duplicate Knowledge Graph Nodes from a reviewed list, undo a merge, and separate evidence fused onto one Node.**
  Switch `features.graph_merge_tools` (off by default). `scripts/facts_merge_plan.py` builds the list from strict name
  matches, as JSON and CSV, read-only. `agnes admin graph merge --plan <file> [--dry-run]` applies it one merge at a time,
  safe to stop and run again, and refuses a merge whose evidence sits in disjoint collections unless the plan allows it,
  and while a facts-extraction pass or submitted batch is running. `agnes admin graph merges`, `undo <id>` and
  `separate <node>` cover the rest. Undo survives a restart because each merge is recorded, and a reader still sees only
  what their collections allow. Postgres only. See `docs/api-reference.md`.

### Fixed
- **Merging two Knowledge Graph Nodes no longer deletes the merged Node's relationships and their evidence.** The merge
  used to delete the Node without moving its Edges, so the database removed them along with their Claims. Edges now move
  to the canonical Node, and an Edge the canonical already has keeps both sets of Claims. Nothing called the merge in a
  shipped surface before this release.
