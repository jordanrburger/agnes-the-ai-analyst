### Fixed
- **The Activity center leaderboard loads in two to three seconds on a large instance, not about 20 seconds,
  once its turn rollup is filled.** Turn days are read from a new per-day rollup, `usage_turn_days`,
  which every write to `usage_turns` keeps current in the same transaction, and the leaderboard's
  per-person rows are cached for 10 minutes per period, so your own leaderboard row can trail your strip
  by up to that. A session whose turn key another person's session shares now falls back to its summary
  in your strip too, as it already did on the leaderboard, so the two agree. The upgrade fills the rollup
  when `usage_turns` has at most 5,000,000 rows; a larger instance gets the full speed-up after
  `python scripts/backfill_usage_turn_days.py` has run once in the app container, and until then shows
  the same numbers at about a quarter of the old wait.
