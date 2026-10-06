### Added
- **`agnes pull` removes local copies of passthrough BigQuery data.** The
  manifest marks passthrough tables, and `materialized` ones built from them
  (`source_passthrough`); pull deletes their local parquets and snapshots.
  On the first pull that sees a passthrough table, again on the first pull
  after one that saw none, and when the set of passthrough tables grows, it
  moves snapshots it cannot attribute to a table (`--from-query`) and that
  were made since the previous such move to a new
  `user/snapshots/.passthrough-quarantine/<timestamp>-<suffix>/` folder
  instead of deleting them; move one back to keep it. It prints one line naming them; `agnes pull --json`, the `agnes
  update` run report and the stdio MCP `pull` result carry
  `passthrough_removed`, `passthrough_unattributed` and
  `passthrough_quarantine`. A `materialized` table withheld only for lack of
  a lineage record, or whose record cannot be read, is marked
  `stored_withheld` (`withheld_stored` at the top level) and not
  `server_only`: pull stops downloading it, in a data package or direct
  table too, and keeps the local copy, and an
  older CLI keeps it too (its download is refused and the pull exits
  non-zero until the CLI updates).
- **`GET /api/sync/manifest` answers `503 manifest_unavailable`** (with
  `Retry-After`) when its `data_packages`, `direct_tables`, `memory_domains`
  or `knowledge_artifacts` section cannot be built, instead of a manifest
  with that section empty; `agnes pull` then changes nothing locally (no
  parquet, snapshot, knowledge corpus or digest is removed) and exits
  non-zero with a retry message.

### Changed
- **Results stored under the service identity are withheld only when the
  tables they were built from read as passthrough.** A materialized parquet,
  a shared artifact snapshot and a service-mode viewer cache entry now record
  the BigQuery tables they read. While any table reads as passthrough, one
  built from a passthrough table, or with no such record (stored before this
  release), is refused `passthrough_path_unsupported` until the next
  materialize or refresh rebuilds it; `agnes pull` removes the local copy
  only of one built from a passthrough table (or, unrecorded, whose query
  names one), and keeps the rest. Every other one is served again. An artifact query over materialized
  BigQuery tables inherits those tables' records. The refusal says "Refresh
  it" only when a refresh can clear it. A materialize run records the
  tables of the new result before it publishes it and narrows the record
  after, so a recorded table built only from service tables stays served
  while it runs and after a failed run; an unrecorded one stays withheld
  until its run writes the record. Postgres app-state only.
- **`agnes admin autodoc` skips a `materialized` BigQuery table that reads as
  passthrough**, since its stored profile was read under the service account.

### Fixed
- **The object-store distribution mirror no longer keeps withheld BigQuery
  parquets.** A materialized parquet withheld from passthrough users is not
  uploaded, its earlier object is deleted and it leaves the mirror index;
  while the modes or a lineage record cannot be read, no BigQuery parquet is
  mirrored and nothing is deleted.

### Internal
- Alembic revisions `0189_stored_result_bases` (adds
  `artifact_data_snapshots.source_bases` and the `materialized_result_bases`
  table; parent `0188_merge_agent_wallet`) and the empty merge
  `0205_merge_stored_result_bases` (`0189_stored_result_bases` +
  `0204_chat_session_delegated_from`). The `materialized_result_bases` repository
  is Postgres-only.
