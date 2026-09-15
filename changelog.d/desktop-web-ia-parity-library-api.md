### Added
- **`GET /api/library` and `agnes library list`** — the same unified Library
  the web `/library` page shows (Knowledge and Capabilities, with owner,
  sharing and access state per row) is now reachable over REST and the CLI,
  paged with an opaque cursor. `agnes stack`, `agnes marketplace`,
  `agnes my-stack` and `agnes catalog` are unchanged and remain the
  specialist commands; the new surface is a read-only façade over the same
  server model.
