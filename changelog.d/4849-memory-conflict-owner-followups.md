### Fixed
- **A memory contradiction applies by itself only for a statement its Decision Owner wrote and
  confirmed.** Words another person typed, several people's turns, a document the assistant
  quoted, or a statement read out of a conversation without the owner confirming it now go to a
  decision request instead. The author is recorded on the proposal when it is created rather than
  taken from whichever evidence row came first.
- **An automatic contradiction resolution can no longer widen knowledge kept for one group to the
  whole organisation.** A contradiction touching an item that does not reach the whole
  organisation always waits for memory review.
- **A disputed item no longer waits without anyone asked.** The decision request is filed when the
  proposal's checks run out of budget, fail or cannot run, and when a newer contradicting
  statement joins an existing proposal; a proposal decided meanwhile, or one kept for admins, is
  never filed.
- **Deciding a memory conflict request with an empty chosen statement is refused**
  (`422 memory_conflict_statement_empty`) instead of recording the literal text "None".
- **Disputed items show as disputed everywhere they are listed:** a memory domain's page and
  `GET /api/memory/domains/{slug}` (`disputed` on each item, also in the Library), the admin
  domain detail, `agnes search` and the item returned when a proposal is decided.

### Internal
- A memory change made through a decision request, and an automatic resolution by a Decision Owner's
  statement, are recorded as `memory.proposal_decide` in the audit log.
- `agnes pull`'s manifest computes the disputed items once instead of once per domain.
