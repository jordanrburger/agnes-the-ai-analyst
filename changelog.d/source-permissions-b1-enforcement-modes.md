### Added
- **BigQuery tables have an enforcement mode, `service` or `passthrough`.**
  The mode is set on each BigQuery source connection (the Data tab,
  `agnes admin connection mode <id> service|passthrough`, or
  `config.enforcement_mode`), and a single table can override it with
  `inherit`, `service` or `passthrough` (its edit dialog and register drawer
  on `/admin/tables`, `agnes admin register-table|update-table
  --enforcement-mode`, MCP `admin_register_table`, `enforcement_mode` on the
  register and registry `PUT` endpoints; Postgres app-state only). A table's
  effective mode is its override, else its connection's mode, else `service`;
  registry rows report `enforcement_mode`, `inherited_enforcement_mode` and
  `effective_enforcement_mode`. Every read decides per table and takes effect
  without a restart. The default stays `service`, which behaves exactly as
  before. See `docs/source-permissions.md`.
- **A `passthrough` table is not read by Agnes in this release.** Reading as
  each person arrives in a later release; until then every live read of a
  passthrough table (`/api/query`, `agnes query`, MCP `query`, catalog
  samples, viewer-mode artifact live data, viewer-identity data apps) answers
  `409 passthrough_reads_unavailable`, and the paths that would copy or share
  it (snapshots, `/api/v2/scan` and `/api/v2/scan/estimate`, the per-table MCP
  lookup, a hybrid `register_bq` sub-query, admin access-policy preview,
  shared-mode artifact live data) are refused `local_copy_forbidden` or
  `passthrough_path_unsupported`. Nothing falls back to the service account.
  Every refusal is `{reason, connection, hint}` and audited
  `source_access.refused`.
- **A query may not read passthrough and service BigQuery tables
  together.** It is refused `400 mixed_enforcement_unsupported`, naming both
  sets of tables, before anything runs. Only the tables the statement names
  are classified, by their full physical target (project included), and a
  refusal names tables only when the caller may read all of them.
- **While any BigQuery table reads as passthrough, a statement run under the
  service identity is checked twice.** Agnes parses it and refuses it when it
  names a passthrough table or view under any spelling, then dry-runs it and
  refuses it when BigQuery reports a passthrough table among the base tables
  it reads (through a view, a wildcard or a routine). A statement Agnes cannot
  parse, one BigQuery cannot list the tables of, and a failed dry run are
  refused `passthrough_path_unsupported` as well, and so is a name that is
  not a plain BigQuery identifier (a snapshot `@` or partition `$` decorator,
  more than three parts). Tables nobody registered stay allowed, so a
  `service` view over unregistered tables keeps working. This covers the
  query push-down, snapshots from a query, hybrid `register_bq` and the
  materialize pass (both of which also refuse `INFORMATION_SCHEMA`), and
  catalog samples and scans of a service table. A project must be a project
  ID: a project number in its place is refused. Passthrough tables get no
  view in the server's analytics database, and its readers refuse statements
  that name them.
- **On that service path, non-admins name BigQuery tables by catalog name
  only.** A backtick, a multi-part table name or a project number in a
  non-admin's `/api/query`, `--from-query` snapshot or scan `where` is
  refused `passthrough_path_unsupported` before Agnes parses it; a correlated
  array path is written `UNNEST(alias.field)`. Admins keep physical paths.
- **BigQuery pipe syntax (`|>`) is refused on every service path, for admins
  too, while any table reads as passthrough** (`passthrough_path_unsupported`).
- **Results stored under the service identity from BigQuery are withheld
  while any table reads as passthrough.** A materialized BigQuery parquet, a
  shared artifact snapshot that read BigQuery and a service-mode viewer cache
  entry are refused `passthrough_path_unsupported`; the manifest marks a
  withheld materialized table `server_only`, and the analytics readers, the
  MCP per-table lookup, hybrid queries and the admin effective-access counts
  do not serve it either. They are served again once no table reads as
  passthrough.
- **A `materialized` BigQuery table left reading as passthrough fails
  closed.** The materialize pass skips it (audited
  `source_access.materialize_skipped`) and every read of it, its stored
  profile included, is refused `passthrough_path_unsupported`.

### Changed
- **A BigQuery table whose mode Agnes cannot work out is refused, not read as
  passthrough.** An unreadable registry, connection list or project setting,
  a stored mode that is not `service` or `passthrough`, or a pin to a
  connection that is not a BigQuery connection makes the mode unresolvable:
  reads of the affected tables and `/api/sync/manifest` answer
  `503 enforcement_unresolvable` with `Retry-After` and do nothing (the
  manifest for every user who can see a broken table, until an admin fixes
  it), the materialize pass skips the table, and no manifest mark or
  documentation page is derived from it. A mode-changing admin write answers
  the same only when the modes cannot be read at all; next to one broken row
  it goes through, the broken row counts as passthrough when deciding whether
  the write widens access, and repairing it to passthrough is refused exactly
  as from `service`. `/api/admin/registry` and the source-connections list
  show such a mode as `null` with `enforcement_error`.
- **Each request decides BigQuery modes from one consistent snapshot.** The
  registry rows, connections and default connection are read in one
  `REPEATABLE READ` transaction, so a request never combines states from
  before and after an admin change, and a table's own row comes from that
  snapshot. A database trigger bumps an epoch on every BigQuery registry or
  connection write, and each process reuses its snapshot until the epoch
  moves: a request costs one small read, and a change is seen by the next
  request. The long-lived DuckLake reader no longer reopens (cutting off
  running queries) when the modes cannot be read; it refuses BigQuery
  statements for that request instead.
- **Making a connection or table passthrough is refused in two cases.** It
  answers 409 `passthrough_blocked_by_materialized` (naming the tables) while
  a `materialized` table would read as passthrough, and 409
  `passthrough_blocked_by_ducklake_file_catalog` on a DuckLake analytics
  backend with a DuckDB-file catalog. Registering a `materialized` BigQuery
  table that would read as passthrough is refused `local_copy_forbidden`.
- **A change that moves tables from passthrough back to `service` asks for
  confirmation.** A BigQuery connection create, update, delete, promotion or
  demotion, a table edit or unregistration, and a `/admin/server-config` or
  setup-wizard save that moves the data project answer 409
  `enforcement_mode_would_widen` with the tables, and write nothing until
  resent with `confirm_widen` (CLI `--confirm-widen`; the Data tab, the edit
  dialog, Unregister, the settings page and the setup wizard ask). The audit
  rows record the widened tables. Registry rows carry
  `enforcement_shared_with`.
- **A write that changes which BigQuery tables read as passthrough queues a
  rebuild**, so the analytics database drops the view of a table that became
  passthrough at once instead of at the next sync.
- **BigQuery enforcement writes take one lock with a 15-second wait.** A
  write that cannot get it answers 409 `enforcement_change_in_progress` and
  changes nothing; retry it.
- **Switching a BigQuery connection to passthrough needs Postgres app-state.**
  On the DuckDB backend it answers the typed `501 requires_postgres_backend`.
- **`data_source.bigquery.enforcement_mode` is not a setting.** Agnes ignores
  it; `/admin/server-config` hides a leftover value and refuses to save one
  (`422 retired_key`, send `null` to remove it), and a value left in
  `instance.yaml` logs a warning at startup.
- **Registering a BigQuery table checks the passthrough gates under the
  enforcement lock**, in the same step as the insert, so a connection or
  table change landing between the check and the insert can no longer slip a
  `materialized` table under passthrough or skip a widening check.
- **A `materialized` BigQuery table's mode is read only when a statement
  names it.** When the modes cannot be read, `/api/query` and
  `--from-query` snapshots that read no such table run as usual; one that
  does still answers `503 enforcement_unresolvable`.
- **`/api/query` reports what its `bytes_scanned` is based on**
  (`bytes_scanned_basis`, `dry_run` for a BigQuery estimate).

### Internal
- Alembic revisions `0184_source_user_credentials`, `0185_chat_session_origin`,
  `0186_merge_source_access`, `0187_table_enforcement_mode`,
  `0188_merge_agent_wallet`, the merge onto `main`,
  `0200_merge_source_access_core`, and `0201_bigquery_enforcement_epoch`
  (the epoch table and its triggers). The credential, OAuth-flow and session
  `origin` schema they create stays unused until delegated reads land.
- `formal/source_permissions/ModeTornRead.tla` models the torn read the
  snapshot removes: the two pre-snapshot read orders are kept as expected
  violations, the snapshot configuration checks clean.
- The orchestrator's view attach takes its set of withheld passthrough views
  as a required keyword, so no caller can default to withholding nothing.
- The Postgres-to-Postgres state copy treats `bigquery_enforcement_epoch` as
  derived state: it is not copied or verified, and the copy ends by giving
  the target a fresh token and a higher epoch so every process reloads its
  BigQuery modes. The copy also reads only the tables and columns the source
  has, so a source on an older release no longer fails on schema the target
  added since.
