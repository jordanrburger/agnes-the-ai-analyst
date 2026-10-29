### Fixed
- **Haiku 5.5 costs are no longer estimated at the long-prompt rate for whole
  days.** The 5x rate above 100,000 prompt tokens now applies only to a single
  call that crossed it. Activity, the Tokens view, Adoption and the session
  browser used to apply it to a day's or a session's summed tokens, so nearly
  every Haiku 5.5 session-day was priced at 5x. Where only totals are known (a
  chat or Codex turn, a session summary) the normal rate applies. Migration
  `0418_usage_turn_days_long_prompt` marks the calls already recorded during
  the upgrade when `usage_turns` has at most 5,000,000 rows; above that, run
  `python scripts/backfill_usage_turn_days.py` once.
