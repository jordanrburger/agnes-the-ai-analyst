### Added
- **Agents and scripts can check whether an artifact's live data loaded.**
  `agnes artifact data-status ARTIFACT` and the MCP tool `artifact_data_status`
  list each query's state (ready, withheld, failed, refused, not run), row count,
  refresh time and how long it took, without running anything. They need only
  the Artifacts switch. The answer says whose numbers it reports (shared,
  personal or none) and why it may be empty: nothing ran yet, or the numbers are
  per reader and only that person's own browser sees them.
- **Each live-data query reports how long it took.** `artifact_data`,
  `artifact_query`, filtered and parameterized runs and the data status carry
  `result_duration_ms` (the run behind the numbers shown) and
  `last_attempt_duration_ms` with `last_attempt_status` (the latest attempt,
  failed ones included), so a failed retry never relabels the duration of the
  result still shown. Results computed before this report no timing.
