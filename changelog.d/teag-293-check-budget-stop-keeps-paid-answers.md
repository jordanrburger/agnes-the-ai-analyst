### Fixed
- **A memory check the daily check budget stops part-way now keeps the answers
  it paid for.** The proposal's check summary shows the right answers with and
  without it instead of 0 of 0, and an evaluation stopped by errors records its
  answers the same way. An evaluation also no longer starts its attempts when
  they would fit a whole day's `check_daily_budget_usd` but not what is left of
  today's. It waits, still **Checking**, until the budget resets, says so on the
  proposal, and leaves what is left of today's budget to smaller proposals that
  fit it.
