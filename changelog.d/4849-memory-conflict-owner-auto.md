### Added
- **A contradiction in corporate memory no longer waits forever when nobody reviews.** When the
  newer statement comes from a person with decision rights on the domain of every item it
  contradicts, the resolution applies by itself once its checks verify it, wherever proposals are
  approved automatically, and the proposal records that owner as its decider. Otherwise the
  item's decision owners, or the admins when it has none, get a decision request showing both
  statements; deciding it needs `memory_conflict_choice` (`new` or `current`, `--keep` on
  `agnes decision-request decide`) and resolves the proposal, and deciding the proposal in memory
  review closes the request. Until then the contradicted item is delivered marked as disputed:
  in chat rules, `agnes pull` bundles, `knowledge_search`, Items you receive, `agnes memory items
  list` and the Corporate memory tab (`disputed` on `/api/memory/received` and
  `/api/memory/items`).
