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

### Added
- **A server-wide cap on per-reader refresh queries, editable live.**
  `artifacts.limits.viewer_query_concurrency_total` (default 8, 1 to 64)
  bounds how many per-reader refresh queries all readers run at once in one
  server process, so many readers opening reports together cannot run four
  queries each. `artifacts.limits.viewer_query_concurrency_per_reader`
  (default 4, 1 to 16) makes the per-reader limit configurable. Both are
  editable in `/admin/server-config` and apply to the next refresh without a
  restart. A query that gets no slot within the query timeout reports the
  server as busy and keeps its last good rows instead of hanging the page.
