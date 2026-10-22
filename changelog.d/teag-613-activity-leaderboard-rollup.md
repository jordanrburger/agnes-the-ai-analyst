### Fixed
- **The Activity center leaderboard loads in about a second on a large instance, not about 20 seconds.**
  Turn days are read from a new per-day rollup, `usage_turn_days`, which every write to `usage_turns`
  keeps current in the same transaction, and the leaderboard's per-person rows are cached for 10 minutes
  per period, so your own leaderboard row can trail your strip by up to that. A session whose turn key
  another person's session shares now falls back to its summary in your strip too, as it already did on
  the leaderboard, so the two agree. An instance with more than 5,000,000 `usage_turns` rows skips the
  backfill during the upgrade: run `python scripts/backfill_usage_turn_days.py` once in the app
  container. Until then the numbers are the same, only as slow as before.
