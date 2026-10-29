### Added
- **Suggest a memory note for everyone without giving it up** (behind the `memory_promotion` switch, off by
  default). An active note's owner gets a statement Agnes drafts from the note without names, edits it, and
  sends only that statement to the organisation's reviewers; the note stays active and is linked privately to
  the suggestion. The owner sees whether it is under review, was shared with the organisation or led to a
  correction, and can withdraw it while it waits. A suggestion never applies without a reviewer, and a note
  whose source turns private has its waiting suggestion withdrawn.
  `PATCH /api/v1/agents/{id}/memories/{memory_id}` gains the `promote` and `withdraw` actions;
  `POST …/promotion-draft` drafts the statement; `agnes agent memory promote` and `withdraw`. Migration
  `0437_memory_item_links` adds the private link table and the trigger that withdraws a link with its signal.
  See `docs/corporate-memory-v2.md`.
