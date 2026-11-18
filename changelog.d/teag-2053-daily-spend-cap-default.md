### Changed
- **Fact extraction now stops at 50 US dollars a day by default.** The daily spend cap
  (`extraction.facts.spend_cap_enabled`, switch `extraction_facts_spend_cap`) is on, and
  `extraction.facts.daily_spend_cap_usd` is 50 when no amount is saved. A large first build then runs over
  several days instead of spending its whole budget at once. An amount of 0 caps nothing, and turning the
  switch off restores the old behavior.
