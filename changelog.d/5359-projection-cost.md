### Changed
- **Marketplace changes and uploaded transcripts no longer make live telemetry sessions re-project in full.**
  Two rollout switches, both off by default and both needing `session_projection_incremental`:
  `session_projection_reattribution` updates the attribution (`source`, `ref_id`) of a live session's stored
  usage events in place after a curated plugin is added or a store entity is approved, hidden or archived,
  instead of projecting every live session again from scratch; `session_projection_merged_incremental` keeps a
  session with an uploaded transcript merged in on the incremental path between uploads instead of rebuilding
  it on every telemetry batch. The usage rows are the same as before. Projection job results report
  `reattributed` and a new `file_window` fallback. Off: projection behaves as before.
