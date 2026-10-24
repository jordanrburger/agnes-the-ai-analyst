### Changed
- **The Activity center's Teams panel no longer singles anyone out through a
  small team.** A team with fewer than 5 accounts, whether a group, a
  directory unit, "No team" or "Not in the directory", is pooled with the
  others into one `Other` team whose tokens, active members and participation
  are recomputed from its members; a directory unit already named `Other`
  joins it, and `Other` is left out while it holds fewer than 5. The 5 is
  fixed. It takes effect on the next render, with no cache to flush.
