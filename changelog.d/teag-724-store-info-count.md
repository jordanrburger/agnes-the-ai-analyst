### Fixed
- **`agnes admin store info` prints "8 entities" instead of "8 entit", and says
  the count covers only the items visible to you.** The summary is built from
  the Store listing, which is scoped to what the caller can see, so a plain
  member's numbers no longer read as the whole Store's total.
