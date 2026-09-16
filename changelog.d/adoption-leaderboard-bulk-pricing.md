### Changed
- **The adoption leaderboard prices a whole page in one query.** Each row
  called the per-user pricing read, and each of those did three reads — one a
  Python fold over that user's ENTIRE session list, because the windowed
  by-model split had no repository aggregate. A `limit=100` page therefore
  issued hundreds of sequential queries and a hundred unpaginated history
  reads. `usage.tokens_by_model_for_users` (both backends of the frozen
  `usage` pair, with a contract test) supplies the windowed `(user, model)`
  split directly, and `usage_stats.costs_for_users` prices the page from that
  one read. Same figure as before: the per-model groups are priced and summed
  rather than a lump total being priced — prices differ per model — so a row
  still matches what the user's own drill-down reports.

### Fixed
- **The adoption leaderboard and a user's own drill-down no longer disagree
  about cost for a session that spanned two models.** The leaderboard priced
  from `usage_session_summary`, which carries one `primary_model` per session,
  while the drill-down prefers the finer `usage_turns` split whenever it
  reconciles with that user's session totals — so the two surfaces put
  different money on screen for the same user in the same window, whenever a
  session used more than one model. The leaderboard now applies the same
  reconciliation, per user (one user mid-backfill must not push everyone
  else's row back to the coarser grain), through a new
  `usage_turns.totals_by_model_for_users` bulk read. `usage_turns` is
  Postgres-only (A3), so a DuckDB-backed instance keeps pricing at the
  session grain on both surfaces — unchanged behaviour, still no 501.
