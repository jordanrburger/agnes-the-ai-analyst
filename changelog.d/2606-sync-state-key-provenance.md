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
  advertised under someone else's identity. The detail surfaces are covered
  too — the catalog table page, the chat citation panel, the support bundle,
  the Tables lens delivery map and the incremental-sync watermark read, where
  a foreign row would have moved `changedSince` forward and silently skipped
  rows rather than merely displaying the wrong number — and the per-table
  **cadence gates** — both the connector path's and the materialized pass's
  own — where a foreign `last_sync` suppressed the sync outright, so the live
  table was never synced at all.
- **The manifest now names the one collision it cannot decide** instead of
  resolving it silently. A row with no provenance keyed by the `id` of a
  differently-named table is either that table's row or an orphan named after
  its id; it is still served (withholding would cost a live table its manifest
  entry until a sync no rebuild triggers), but the warning lets an operator
  end the ambiguity by syncing that table.
- A row written before this release carries no provenance and keeps its
  previous id-first resolution, so nothing changes for it until its next sync
  — as does every row on the DuckDB app-state backend, where the column does
  not exist (Postgres-only under the PG-first ratchet; see
  `docs/migrations.md` -> "Extending an EXISTING (frozen pre-A3) pair"). The
  migration's backfill labels only rows that match no registered table at all,
  and never guesses on one that might belong to a live one.
- **Unregistering a table now clears its sync bookkeeping under both its id
  and its name, and only where it can prove the row is that table's.**
  Clearing by name alone left the id-keyed row of a table whose `id` and `name`
  differ behind, under a string any later table is free to be named — which is
  how these stale rows came to exist. Clearing blindly by both, however, would
  delete the current state *and the whole sync history* of a different table
  that is still registered, since the id and name namespaces are allowed to
  overlap; a candidate row any still-registered table resolves to is now left
  alone, and the check plus the delete run under the registry write lock for
  that key so a concurrent re-registration cannot lose its fresh state.
- **A sync write can no longer land on another table's row.** A write from the
  name-fallback branch is dropped when the key it targets already belongs to a
  table that resolved it as its registry id, and a row that legitimately
  changes hands takes neither the previous table's data nor its sync history
  with it. (Postgres only — the frozen DuckDB app-state backend stores no
  provenance and behaves exactly as before.)
