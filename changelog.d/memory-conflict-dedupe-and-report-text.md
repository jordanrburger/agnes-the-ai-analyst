### Fixed
- **The same correction from two conversations now opens one conflict
  proposal and one decision request.** A `resolve_conflict` with the same
  target item and the same statement as an open conflict proposal joins it as
  more support, when both name the same domains and scope.
- **A decision owner's own problem report can now settle a contradiction.**
  Report a problem stored the note wrapped in "(a reported problem with the
  item …)", so it never matched the corrected statement word for word and the
  owner path could not apply. The note is now stored alone; the reported item
  stays linked and the improvement agent is always shown it.
