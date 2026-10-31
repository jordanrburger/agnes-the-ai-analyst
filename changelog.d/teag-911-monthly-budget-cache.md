### Fixed
- An agent over its monthly token budget is refused again within the cache
  window after its usage counter expires. A completion that landed after the
  cached month-to-date total expired used to re-create the cache holding only
  that completion's tokens, so for up to a minute the budget check compared the
  cap against a few thousand tokens instead of the month's total and let runs
  through. The cache is now only ever seeded from the usage ledger (plus usage
  still waiting to be written) and increments never create it.
