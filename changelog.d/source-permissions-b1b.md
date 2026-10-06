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
  data project.
- **Saves of the instance configuration overlay in different processes no
  longer overwrite each other.** Every overlay save (server configuration,
  setup wizard, artifact summaries, group sources, initial workspace) held
  only a per-process lock, so a save in another worker or role process could
  read the file before a concurrent save landed and write it back without
  that change, including a just-changed BigQuery data project. They now also
  take an OS file lock beside the overlay, which serializes saves between
  processes that share the state directory on one host.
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
  through `/api/query/hybrid` or `/api/query` by splitting its BigQuery path
  with comments.** When DuckDB could not serialize a statement (a `PIVOT`
  inside a subquery or common table expression), the analytics readers fell
  back to a name scan that did not skip comments, so a statement naming
  `bq.<dataset>/**/.<table>` returned the table's rows. The scan now reads
  the statement with DuckDB's own tokenizer, and refuses it when one of its
  readings cannot be produced (a literal BigQuery cannot end, such as `'a\'`)
  and it mentions a passthrough table, instead of skipping that reading. The
  hybrid endpoint refuses a main statement that names a passthrough table,
  and, while any table reads as passthrough, a `bq.<dataset>.<table>` path
  that is not registered (an unregistered view over a passthrough table read
  its rows), `passthrough_path_unsupported` before it opens the analytics
  database. A path counts as registered only when a `remote` BigQuery table
  reads that table in the data project the `bq` catalog is attached to: a
  table's `bucket` label, a `materialized` table, or a table in another
  project no longer lets the path through. Through the BigQuery extract's catalog (`bigquery.<name>`) it
  reads only a table that may be read now, by its catalog name: a service
  `remote` table, or a `materialized` table whose stored result is not
  withheld. A registry id there (`bigquery.<id>`) is refused, by the
  hybrid check and by the read guard, so a withheld or passthrough table
  whose id differs from its name cannot be read under its id.
- **A `$$` directly after a name no longer hides the rest of a statement
  from `/api/query`'s checks.** The SQL masker opened a dollar-quoted string
  at `x$$`, which DuckDB reads as one identifier, so a direct BigQuery path
  later in the statement was blanked before the path and grant checks, and an
  analyst could read a registered BigQuery table without a grant. A dollar
  quote now opens only where DuckDB opens one.
- **A BigQuery quoted name with escape sequences is read decoded.**
  `` `fin.ue\x5fsrc` `` names `fin.ue_src` in BigQuery, and the passthrough
  checks now read it that way.
- **A service view over a passthrough table is refused on every path, as
  documented.** Only the BigQuery push-down checked what a service view reads;
  a statement DuckDB joined locally, a snapshot from a query, the per-table
  MCP lookup, the admin access-policy preview and a hybrid statement's main
  SQL read the view under the service identity, and a registered non-BigQuery
  table's name in a comment (`SELECT * FROM svc_view -- loc`) was enough to
  leave the push-down. Each of them now asks BigQuery (a dry run) which
  tables a service table reads and answers
  `400 mixed_enforcement_unsupported` when one is passthrough; a comment no
  longer moves a statement off the push-down. The answer is remembered per
  process only for a base table; a view is checked on every read, so a view
  redefined in BigQuery to read a passthrough table is refused on the next
  read. A table whose BigQuery name contains a space is checked like any
  other.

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
