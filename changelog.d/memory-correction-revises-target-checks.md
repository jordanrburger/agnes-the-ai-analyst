### Fixed
- **A memory correction can now reach `verified`.** An `update` or
  `resolve_conflict` proposal used to re-run its target item's own checks as
  regression checks. Those checks assert the fact being corrected, so every
  real correction ended `unverified: regression` and could not auto-apply or
  go through its Decision Owner. Check drafting now revises each target check
  whose answer the correction changes: the question stays the same and the
  expected claim becomes the corrected fact. The revised check runs in place
  of the original, and on approval it replaces the original as the item's
  check. Target checks the correction leaves alone, and every other item's
  checks, still run as regression checks; after a verified correction is
  applied, the target checks that held stay active on the item.
