### Fixed
- **`agnes admin store info` prints "8 Store Items visible to you" instead of
  "8 entit".** The summary is built from the Store listing, which is scoped to
  what the caller can see, so a plain member's numbers no longer read as the
  whole Store's total.
