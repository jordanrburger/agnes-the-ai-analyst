### Changed
- **The Activity center's Teams panel no longer singles anyone out through a
  small team.** A team with fewer than 5 accounts, whether a group, a
  directory unit, "No team" or "Not in the directory", is pooled with the
  others into one `Other` team whose tokens, active members and participation
  are recomputed from its members, leaving out anyone a listed team already
  counts; a group or directory unit already named `Other` joins it, and
  `Other` is left out while it holds fewer than 5. The 5 is fixed. With
  groups as teams, two listed groups that share most of their people can
  still be compared by difference; directory units do not overlap. It takes
  effect on the next render, with no cache to flush.
