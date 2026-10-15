### Changed
- **A personal artifact agent that ran out of budget no longer waits for the 1st.**
  The sweep checks the remaining budget before a wake starts and retries every
  15 minutes without spending a wake, so raising `personal_agent.autonomous_budget_usd`
  takes effect within 15 minutes. The person gets one inbox notification per
  month when the budget runs out, and events their agent has not handled yet are
  kept past the 90-day event retention.

### Removed
- **The per-person daily message cap of the personal artifact agent.** The
  `personal_agent.max_messages_per_day` setting is gone; a person controls how
  often the agent messages them through its standing rules. The 24 wakes a day
  cap stays.
