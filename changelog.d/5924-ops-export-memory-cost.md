### Added
- **The ops export says where the memory loop's money goes and whether it helps.** `llm_daily` and
  `llm_calls_recent` now carry prompt-cache read and write tokens, the provider and whether a call was
  priced at a batch discount, and `llm_daily` an estimated cache share of the cost. `proposals_recent`
  adds how many check evaluations a proposal had, the attempts behind its baseline and candidate
  rates and what the latest check cost. A new `memory_checks_daily` view counts evaluations per day,
  trigger and status, including those that ended with both arms at 0 %, and two new tables,
  `memory_impact` and `memory_impact_nodes`, export the conversation-success comparison
  that `agnes admin memory impact` shows. New columns are empty on an instance that has not
  upgraded, never zero. The destination tables need the matching columns first; see
  `docs/observability.md` → *Ops export*.
