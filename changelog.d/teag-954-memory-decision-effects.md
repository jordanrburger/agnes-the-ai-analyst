### Added
- **Memory decisions state their effect and leave a record.** The approve dialog on
  Improvement shows who the item will reach (and warns when a group can't read its
  domain), names the items a conflict resolution or retirement will retire, and reads
  **Approve without checks** once the statement was edited. Retire proposals show their
  reason, decided proposals link to the item and revision they produced, a semantic
  finding moved to memory reads **Moved to memory**, and a retired item says who retired
  it, through which proposal and why. Behind the rollout switch
  `memory_decision_effects` (off by default); who retired an item and the retire note
  are recorded either way. New `GET /api/memory/reach`.
