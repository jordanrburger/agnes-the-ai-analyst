### Changed
- **Four proven corporate memory behaviours are now on by default.** Groups
  listed under `corporate_memory_v2.knowledge_groups` keep their own knowledge
  (`memory_group_scoped_knowledge`), knowledge naming an agreed metric or
  glossary term waits for a person (`memory_defined_term_guard`), a memory check
  stops once its proposal can no longer be verified (`memory_check_early_stop`),
  and related memory proposals are merged into one (`memory_proposal_merge`).
  Each switch stays in Instance settings, so an instance can still turn one off.

### Removed
- **The switches for memory decision effects, Review counts, the five
  Improvement tabs and curator review tools are gone.** These have been on by
  default since 2026-11-04 and are now how Agnes works, with no off position:
  `features.memory_decision_effects`, `features.improvement_review_counts`,
  `features.improvement_five_tabs` and `features.memory_curator_tools`. A value
  left in an instance's settings is ignored and hidden from `agnes admin config
  export`; `agnes admin config apply` skips it with a note, and a save that sets
  it is refused. Send `null` to remove a leftover value.
