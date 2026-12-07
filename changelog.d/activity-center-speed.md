### Added
- **Admins can see where the time goes on the Activity page.** The summary and tokens requests carry a
  `Server-Timing` response header with the duration of each phase. Other users see no change.

### Changed
- **The Activity center page appears at once and its data loads faster.** The header, period picker and
  record tabs show immediately and each block fills in as its own data arrives. A block that fails shows its own
  retry. The Sessions page number is kept in the address.
- **The community and skills blocks are kept for ten minutes per period and refreshed by a background job.** They
  can lag a publish or a marketplace sync by up to ten minutes, and no longer wait on a first load after a restart.
  Your own activity numbers and token totals are read fresh on every load.

### Internal
- Per-user activity reads look up only the caller's own session keys, read the strip in one query, and read team
  membership in one query instead of one per group.
- Three Postgres-only indexes serve per-user reads: `audit_log (user_id, timestamp DESC, id DESC)`,
  `idx_usage_session_user_started` and a covering `idx_usage_events_user_time_tool`. A table over 1,000,000 rows
  skips its index at startup and logs the `CREATE INDEX CONCURRENTLY` statement to run off-peak.
- `scripts/bench_activity_leaderboard.py` measures every Activity endpoint against budgets and compares the output
  of two trees.
