### Added
- **A responder can mark an issue report a duplicate of another.** Behind the new `issue_duplicates` rollout switch
  (off by default; it also needs responder queues and `issue_participants` on). A responder of the duplicate, or an
  admin, names the original report and a reason (`POST /api/issues/{id}/duplicate`, the Mark as duplicate form on the
  report's responder panel, `agnes issue duplicate <report> --of <original>`, MCP `issue_mark_duplicate`). The
  duplicate is resolved here and reads "Tracked in #N" to its reporter, with a button to open the original; replies on
  it are refused with `409 marked_duplicate`, pointing at the original. Its reporter and participants join the
  original as participants, up to the original's 20: anyone past the limit, or who cannot see the original, is left
  out, listed in the answer and in the original's participant history. A duplicate the support tracker holds is
  withdrawn from it (`op: "withdraw"`, its reason naming the original), which needs `issue_withdraw` on; with it off,
  marking such a report answers `409 withdraw_not_available`. The mark and its reason show only in both reports'
  responder history. See `docs/issue-reporting.md` (Duplicates) (#ISSUE).
