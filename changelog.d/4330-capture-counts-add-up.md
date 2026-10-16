### Fixed
- **The capture counts on Loop health now add up.** The references found in
  conversations are split into buckets that sum to the total: stored as memory
  signals, stored as Open Knowledge Questions, dropped by reason, waiting for a
  retry, abandoned, and captured before each reference's outcome was recorded.
  Before, references on captures waiting for a retry and on captures stored
  before outcome tracking fell into no bucket, so the numbers left a gap. Shown
  the same way on `/admin/improvement/health`, `GET /api/memory/pipeline` and
  `agnes admin memory pipeline`.
- **A capture whose store hit a Postgres deadlock, serialization failure or
  dropped connection no longer spends a retry attempt.** It stays pending and is
  retried; any other store failure still counts toward the three attempts.

### Added
- **Loop health lists the open memory proposals whose evidence no stored signal
  backs**, with a count on the page, on `GET /api/memory/pipeline`
  (`unbacked_evidence`) and in `agnes admin memory pipeline`. Review them before
  setting the memory approval policy to `auto`.

### Changed
- **`captures.pending` and `captures.abandoned` on `GET /api/memory/pipeline`
  now count references, not conversations**, like the other capture fields. The
  conversation counts moved to the new `captures.pending_conversations` and
  `captures.abandoned_conversations`. `captures.stored` no longer includes
  `knowledge_missing` references, which are the new `captures.questions`.
