### Fixed
- **A per-reader artifact with many live queries loads several times faster
  on first open.** The reader's refresh used to run the report's queries one
  after another, so a 16-query report took the sum of all 16 before anything
  showed. It now runs up to four at a time (one fewer than the instance's
  per-user concurrent-scan limit, `api.scan.max_concurrent_per_user`, when
  that is lower), each still under the reader's own identity with the same
  access checks, timeout, result-size cap and audit as before. The four are
  shared by everything one reader refreshes at once, so two reports open side
  by side never run more than four queries together.
