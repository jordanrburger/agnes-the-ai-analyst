### Fixed
- **A stale table's sync bookkeeping can no longer be served as a different,
  live table's.** `sync_state.table_id` holds either a `table_registry.id` or
  a bare table name, and the row said nothing about which — so a leftover row
  named `sales`, from a source that is no longer connected, was resolved
  id-first onto a live table registered as `Sales` (id `sales`). The manifest
  advertised that table with the stale row's hash and a parquet that does not
  exist; `/api/admin/registry`, `agnes catalog`, the package pages and the
  distribution mirror reported the same row as its status. A new
  `sync_state.key_kind` records which of the two a writer stored, and every
  reader resolves through one shared helper that refuses a match the row's own
  provenance contradicts. A name-keyed row that no registered table backs is
  now omitted from the manifest and skipped by the mirror rather than
  advertised under someone else's identity.
- A row written before this release carries no provenance and keeps its
  previous id-first resolution, so nothing changes for it until its next sync
  — as does every row on the DuckDB app-state backend, where the column does
  not exist (Postgres-only under the PG-first ratchet; see
  `docs/migrations.md` -> "Extending an EXISTING (frozen pre-A3) pair"). The
  migration's backfill stamps `name` only where it is provable from the
  registry and never guesses on the ambiguous case.
