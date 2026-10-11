### Changed
- **The corporate-memory improvement agent proposes `resolve_conflict` when a signal says an existing item is
  wrong**, instead of an `update` that overwrites it. The proposal targets the contradicted item, carries the
  signal's statement and evidence, and always waits for a person: approving it replaces the item's statement,
  rejecting it keeps the item. A single contradicted item is enough; before, a conflict naming no second item was
  turned into an `update`. A refinement of an item that was right when written, or a note that it has since
  changed, is still an `update`. A `Memory Improvement` profile whose instructions are the earlier built-in
  default, unedited, is moved to the new default at startup; edited instructions are left alone.
