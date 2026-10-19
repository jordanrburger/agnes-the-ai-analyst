### Fixed
- **Memory checks no longer spend past the daily check budget.** Every check
  attempt now reserves its expected cost before it starts, counting attempts
  still running and those whose cost has not reached the ledger yet, so
  parallel attempts can no longer each see room in the budget and overrun it
  together. A check that would cross the budget waits for the next UTC day.
- **Proposals stopped by the check budget are checked again on their own.**
  After the budget resets they are re-queued oldest first (up to three times),
  instead of waiting until someone re-runs them. A proposal waiting on the
  budget shows its place in the queue and when its checks run.

### Added
- **The check budget is visible before it bites.** Loop health shows a warning
  when today's memory check spend is near, at or over the budget, with a link
  to the setting, and the admin overview lists proposals waiting on a spent
  budget under Needs fixing. `GET /api/memory/pipeline` and
  `agnes admin memory pipeline` report the budget state, the reset time and
  how many proposals wait; memory proposals carry `check_wait`.
