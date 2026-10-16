### Added
- **A support-tracker sender can now see which changes a report ignored, and
  why.** With `"per_change_results": true`, `POST /api/support/changes` lists
  in `ignored_changes` every valid change that applied nothing because the
  report would not take it, with its position, issue id and key, a `reason`
  (`other_ticket`: the report is linked to another ticket, named in
  `linked_key`; `resolved_unlinked`: the report was resolved here while it had
  no key). The answer is still `200` (or `409` when a concurrent push won, the
  list included). Before, both looked like an ordinary out-of-date change, so
  a ticket whose key changed (a project rename or a move) stopped updating its
  report with nothing for the sender to report. Additive: such a change is
  still counted in `stale`. See `docs/api-reference.md` under
  `/api/support/changes`.
