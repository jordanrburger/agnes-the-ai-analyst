### Changed
- **Fact extraction now stops at 50 US dollars a day by default.** The daily spend cap
  (`extraction.facts.spend_cap_enabled`, switch `extraction_facts_spend_cap`) is on, and
  `extraction.facts.daily_spend_cap_usd` is 50 when no amount is saved. A pass that reaches the cap stops, and
  extraction continues with the next pass after 00:00 UTC (the tail of the next crawl, or an admin trigger),
  so a large first build is spread over days instead of spending its whole budget at once. An instance that
  already runs a large extraction is held to the same amount until an admin sets another one in
  `/admin/server-config`; 0 caps nothing, and turning the switch off restores the old behavior.
