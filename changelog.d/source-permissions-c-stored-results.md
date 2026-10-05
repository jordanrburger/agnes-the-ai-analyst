### Added
- **`agnes pull` removes local copies of passthrough BigQuery data.** The
  manifest marks passthrough tables (`source_passthrough`); pull
  deletes their local parquets and snapshots, plus, on the first pull after
  the first passthrough table, snapshots it cannot attribute to a table
  (`--from-query`). It prints one line naming them, with the unattributed
  snapshots listed separately; `agnes pull --json`, the `agnes update` run
  report and the stdio MCP `pull` result carry `passthrough_removed` and
  `passthrough_unattributed`.

### Changed
- **Results stored under the service identity are withheld only when the
  tables they were built from read as passthrough.** A materialized parquet,
  a shared artifact snapshot and a service-mode viewer cache entry now record
  the BigQuery tables they read. While any table reads as passthrough, one
  built from a passthrough table, or with no such record (stored before this
  release), is refused `passthrough_path_unsupported` and its parquet is
  removed by `agnes pull` until the next materialize or refresh rebuilds it;
  every other one is served again. An artifact query over materialized
  BigQuery tables inherits those tables' records. The refusal says "Refresh
  it" only when a refresh can clear it. A materialize run records the
  tables of the new result before it publishes it and narrows the record
  after, so a table built only from service tables stays served while it
  runs and after a failed run. Postgres app-state only.
- **`agnes admin autodoc` skips a `materialized` BigQuery table that reads as
  passthrough**, since its stored profile was read under the service account.

### Internal
- Alembic revisions `0189_stored_result_bases` (adds
  `artifact_data_snapshots.source_bases` and the `materialized_result_bases`
  table; parent `0188_merge_agent_wallet`) and the empty merge
  `0204_merge_stored_result_bases` (`0189_stored_result_bases` +
  `0203_chat_session_private_since`). The `materialized_result_bases` repository
  is Postgres-only.
