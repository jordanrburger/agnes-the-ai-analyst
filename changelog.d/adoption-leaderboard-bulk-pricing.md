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
