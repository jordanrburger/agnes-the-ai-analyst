### Fixed
- **The same correction from two conversations now opens one Improvement
  Proposal and one Decision Request.** A `resolve_conflict` with the same
  target Memory Item and the same statement as an open `resolve_conflict`
  proposal joins it as more support, when both name the same domains and scope.
- **A decision owner's own problem report can now settle a contradiction.**
  Report a problem stored the note wrapped in "(a reported problem with the
  item …)", so it never matched the corrected statement word for word and the
  owner path could not apply. The note is now stored alone; the reported item
  stays linked, the improvement agent is shown it, and a report only joins an
  open proposal about that same item.
