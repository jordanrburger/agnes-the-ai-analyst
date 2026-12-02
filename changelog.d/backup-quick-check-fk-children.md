### Fixed
- **The nightly Postgres backup no longer reports a healthy dump as failed once Collections
  vectors exist.** The quick restore check skips the rows of `corpus_chunks`, but it loaded the
  rows of `corpus_chunk_vectors`, which reference them, so restoring the foreign key failed and
  `PG_STATUS` read `FAILED`. The check now also skips every table that references a skipped table
  through a foreign key or is a partition of one, directly or through other tables; this also
  covers an instance whose *Tables skipped by the quick check* names only `corpus_chunks`. The
  weekly full restore still loads every table. The new behaviour comes with the VM's backup script from the
  `customer-instance` module; until a VM runs that version, keep listing the referencing tables there.
