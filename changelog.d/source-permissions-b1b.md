### Changed
- **BigQuery dataset metadata tables `__TABLES__` and `__TABLES_SUMMARY__`
  are refused like `INFORMATION_SCHEMA`.** While any BigQuery table reads as
  passthrough, a hybrid `register_bq` sub-query or a materialized table's SQL
  that names one, or that BigQuery reports reading one, is refused
  `passthrough_path_unsupported`: they list passthrough tables' names, sizes
  and row counts.
- **A service-identity BigQuery statement larger than 256 KiB is refused**
  `passthrough_path_unsupported` ("too large to verify") while any table reads
  as passthrough, before Agnes parses it or sends it to BigQuery.
- **A registration of another source type can no longer overwrite a
  BigQuery table.** A data app's table, a collection upload, an internal
  table or a connector's discovery that reuses a BigQuery table's id answers
  `409 table_id_taken` and leaves the BigQuery row (and its mode) as it was.

### Fixed
- **BigQuery enforcement writes outside the admin endpoints take the same
  lock.** Seeding the first BigQuery connection at startup could demote a
  passthrough default an admin created at the same moment and install a
  service default; it now runs under the enforcement lock and never changes
  which connection is the default once one exists. A connection edit read the
  stored connection before taking the lock, so an edit that did not touch the
  mode could revert another admin's concurrent mode change; it now reads it
  under the lock. Every `server-config` or setup-wizard save that touches
  `data_source.bigquery` takes the lock, not only one predicted to move the
  data project, so saves in different processes are serialized.
- **Checking a long chain of common table expressions no longer takes
  seconds.** The service-statement check resolved each table name against
  every enclosing `WITH` clause again, so a 4,000-CTE statement took about
  7 s before any refusal or dry run; it now takes well under a second.
- **The catalog-names rule for non-admins now sees a table inside a derived
  table and after a parenthesised query.** `FROM (SELECT * FROM fin.ue)` was
  read as one name `SELECT*`, and a set operation whose second operand starts
  with `FROM` inside a parenthesised call (`IN ((SELECT 1) UNION ALL FROM
  fin.ue)`) was skipped, so a non-admin's BigQuery path there passed the rule
  (the parser check still refused a passthrough table).
- **A passthrough table can no longer be read under the service identity
  through `/api/query/hybrid` by splitting its BigQuery path with comments.**
  When DuckDB could not serialize a statement (a `PIVOT` inside a subquery or
  common table expression), the analytics readers fell back to a name scan
  that did not skip comments, so an admin's hybrid statement naming
  `bq.<dataset>/**/.<table>` returned the table's rows. The scan now reads the
  statement with comments blanked, and the hybrid endpoint refuses a main
  statement that names a passthrough table `passthrough_path_unsupported`
  before it opens the analytics database.
- **A service view over a passthrough table is refused on every path, as
  documented.** Only the BigQuery push-down checked what a service view reads;
  a statement DuckDB joined locally, a snapshot from a query, the per-table
  MCP lookup, the admin access-policy preview and a hybrid statement's main
  SQL read the view under the service identity, and a registered non-BigQuery
  table's name in a comment (`SELECT * FROM svc_view -- loc`) was enough to
  leave the push-down. Each of them now asks BigQuery (a dry run, remembered
  per process) which tables a service table reads and answers
  `400 mixed_enforcement_unsupported` when one is passthrough; a comment no
  longer moves a statement off the push-down.

### Internal
- A test fails when the installed `sqlglot` is outside the range
  `pyproject.toml` declares, so a stale shared virtualenv fails loudly
  instead of failing one BigQuery classifier test.
- `formal/source_permissions/lean/` proves the BigQuery mode-resolution rule
  (`ModeResolution.lean`: a passthrough row protects its physical table,
  registering a row never widens another, raising a row to passthrough never
  lowers another), and `formal-models.yml` gains a `lean` job that installs
  the pinned toolchain, refuses `sorry`, and builds every Lean project under
  `formal/`. The workflow also runs on changes to `src/source_access/`.
- The service-identity BigQuery transport guard now names, for every
  allowlisted transport that claims a gate, the behavioural test proving a
  statement over a passthrough table is refused through it, and fails when a
  gated transport has none; two allowlist reasons that overstated the read
  guard and the push-down-only check are corrected.
