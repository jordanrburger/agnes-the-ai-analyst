### Fixed
- **A memory check no longer ends "the daily check budget was spent" while the budget has room.**
  An attempt that failed in the chat engine and spent nothing held back a full attempt's
  estimate for 90 seconds. With parallel attempts a few such failures made the budget look
  spent, so the proposal ended `unverified` with `budget_exhausted` and waited for the budget
  to come back. The next attempt now waits for those held-back estimates to clear and the
  evaluation goes on. `budget_exhausted` now means only that the day's recorded spend leaves
  no room. The pipeline's budget state, a proposal's check wait and an edit's `budget_spent`
  also say "spent" only then. An evaluation that ends `error` (engine errors, or a provider
  refusing to draft) is checked again on the next tick, once. The runner is no longer bound
  by the per-person chat spend cap (`chat.daily_anthropic_spend_usd`):
  `corporate_memory_v2.check_daily_budget_usd` alone caps check spend. An attempt's error now
  names its cause: `chat_limit` when a sending limit refused the turn, and `turn_failed` with
  the engine's error kind. See `docs/corporate-memory-v2.md` → *Cost*.
