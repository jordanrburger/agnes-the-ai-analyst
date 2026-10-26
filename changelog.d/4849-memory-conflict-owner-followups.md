### Fixed
- **A memory contradiction applies by itself only for a statement its Decision Owner typed and
  confirmed, word for word.** Words another person typed, several people's turns, a document the
  assistant quoted, a lesson read out of a conversation, or a statement the improvement agent
  reworded now go to a decision request instead. The author and the statement they typed are
  recorded on the proposal when it is created, rather than taken from whichever evidence row came
  first.
- **An automatic contradiction resolution can no longer widen who receives an item.** A
  contradiction touching an item that does not reach the whole organisation, or one that would move
  the item into a domain it is not already in, always waits for a person.
- **A disputed item no longer waits without anyone asked.** The decision request is filed when the
  proposal's checks run out of budget, fail, cannot run or go stale, and when a newer contradicting
  statement joins an existing proposal, and right away when memory checks are switched off, since
  then nothing can apply by itself; a proposal decided meanwhile, or one kept for admins, is never
  filed.
- **A memory conflict request is decided only by someone with decision rights on every
  contradicted item's domain**, either way (`403 memory_conflict_not_a_curator`). Such a request
  is routed by its items' domains and can no longer be moved to another domain
  (`409 memory_conflict_not_movable`).
- **Deciding a memory conflict request with an empty chosen statement is refused**
  (`422 memory_conflict_statement_empty`) instead of recording the literal text "None".
- **Disputed items show as disputed everywhere they are listed:** a memory domain's page and
  `GET /api/memory/domains/{slug}` (`disputed` on each item, also in the Library), the admin
  domain detail, `agnes search` and the item returned when a proposal is decided.

### Internal
- A memory change made through a decision request, and an automatic resolution by a Decision Owner's
  statement, are recorded as `memory.proposal_decide` in the audit log.
- `agnes pull`'s manifest computes the disputed items once instead of once per domain.
