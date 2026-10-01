### Internal
- The large-table `reset_all` regression test no longer times out in the
  merge queue: it seeds 200,000 `usage_events` rows instead of 300,000 (the
  unbatched single DELETE still crashes DuckDB 1.5.2 at that size, 8 of 8
  trials) and carries its own 180 s pytest timeout above its 60 s seed and
  90 s reset subprocess budgets, so a slow runner reports the subprocess's
  own failure instead of the suite-wide 60 s kill.
