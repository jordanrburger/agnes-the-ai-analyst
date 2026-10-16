### Added
- **A support-tracker sender can now see which changes a report ignored, and
  why.** With `"per_change_results": true`, `POST /api/support/changes` lists
  every valid change that applied nothing because the report would not take
  it in `ignored_changes`, with its position, issue id and key, a `reason`
  (`other_ticket`: the report is linked to another ticket, named in
  `linked_key`; `resolved_unlinked`: the report was resolved here while it had
  no key) and still answers `200`. Before, both looked like an ordinary
  out-of-date change, so a ticket whose key changed (a project rename or a
  move) stopped updating its report with nothing for the sender to report.
  Additive: such a change is still counted in `stale`. See
  `docs/api-reference.md` under `/api/support/changes`.
