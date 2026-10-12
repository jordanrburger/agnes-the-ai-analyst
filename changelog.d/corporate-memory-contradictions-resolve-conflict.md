### Changed
- **The corporate-memory improvement agent proposes `resolve_conflict` when a signal says an existing item is
  wrong**, instead of an `update` that overwrites it. The proposal targets the contradicted item, carries the
  signal's statement and evidence, and always waits for a person: approving it replaces the item's statement,
  rejecting it keeps the item. A single contradicted item is enough; before, a conflict naming no second item was
  turned into an `update`. A refinement of an item that was right when written, or a note that it has since
  changed, is still an `update`. A `Memory Improvement` profile whose instructions are still the earlier
  built-in default, unedited, now runs the new default; edited instructions are used as they are.
- **An `update` proposal the improvement agent wrote before this change always waits for a person**, under
  `approval_policy: auto` and on the trusted-upstream path, because it may be a contradiction filed as an update.
  Proposals written from now on carry `conflict_aware` in their payload and follow the policy as before.
