### Changed
- **Google sign-in uses PKCE** (`code_challenge_method=S256`).
- **The BigQuery service views use the same data project as every other
  BigQuery path.** The extract's ATTACH, the view of every table without a
  `bq_fqn`, admin registration checks and the drift check now take
  `BIGQUERY_PROJECT`, else the default BigQuery connection's project, else
  `data_source.bigquery.project`. An instance whose default connection names
  a different project than `instance.yaml` now attaches the connection's
  project on its next rebuild, and while a default connection exists the
  `instance.yaml` project no longer changes what any table reads. The
  extract's jobs and view queries bill to the resolved billing project (the
  connection's `billing_project`, else `data_source.bigquery.billing_project`,
  else the data project) instead of the data project.
- **A data project move rebuilds the BigQuery extract, and until it does no
  service view reads the old project.** Creating, updating, deleting or
  promoting the default BigQuery connection, or a `/admin/server-config` or
  setup-wizard save, that changes the resolved projects queues an extract
  rebuild. Every read connection, the long-lived DuckLake reader included,
  compares the extract's attach target with the resolved data project and
  detaches the service BigQuery source while they differ, so a query on a
  BigQuery service view fails until the rebuild lands.
- **An extract built before this release keeps serving BigQuery service views
  after the upgrade and is rewritten at startup.** Its attach target names
  only the data project; it matches while that project is unchanged, even
  when a separate billing project resolves, and every process queues an
  `analytics-rebuild` job at startup that rewrites it with the billing
  project.
- **Keboola auto-discovery no longer overwrites a table registered under the
  same id after its plan was built.** The row is skipped and counted in
  `skipped`. Registering a table re-checks its id under the table lock and
  answers 409 when another registration landed first.
- **BREAKING** **`POST /api/query/hybrid` now also refuses calls to
  `bigquery_query`, `bigquery_scan`, `bigquery_execute`, `bigquery_jobs` and
  `query`** (`Blocked SQL pattern`, `blocked_keyword` names the function): a
  SQL string built at run time cannot be checked. `query_table` was already
  refused.
- **BREAKING** **A credential minted for one chat session can no longer drive
  a different session, on every instance.** Its messages, approvals,
  questions, chat tickets and join tickets for another session answer
  `403 session_credential_mismatch`, whether or not the instance reads any
  source with delegated credentials.
- **BREAKING** **Direct-path refusals no longer name registered tables the
  caller cannot read.** `registered_as` is gone from `bq_path_access_denied`,
  `sf_path_access_denied`, `kbc_path_access_denied` and
  `databricks_access_denied` (whose `message` now names the path as written).
  A path whose policied registered row the caller is not granted answers
  `bq_path_access_denied`, `sf_path_access_denied`, `kbc_path_access_denied`
  or `databricks_access_denied` instead of `bq_path_policied`,
  `sf_path_policied`, `kbc_path_policied` or `dbx_path_policied`; the
  `*_path_policied` answers, still carrying `registered_as`, remain for a
  policied row the caller is granted. `500 policy_error` carries `table` only
  when the caller is granted that table.
- **The artifact reader-host handoff and embed codes refuse chat-session and
  MCP-connector tokens** (`403 handoff_needs_session`,
  `403 embed_codes_interactive_only`). Open the artifact in your own
  signed-in browser.
- **The web chat opens a data-app preview only from the Agnes preview tool's
  own result**, never from preview-shaped JSON in another tool's output.

### Fixed
- **A non-admin query is refused when Agnes cannot list the attached source
  catalogs** (`503 catalog_gate_unavailable`). It used to skip the check that
  stops a query naming an un-granted source catalog directly and run anyway.
- **A BigQuery `bq_path_policied` refusal matches the path's full physical
  target (project included) against the caller's granted rows**, so an
  ungranted policied row in another project no longer blocks the caller's own
  table or appears in the answer. A policy that fails on a table the caller
  is not granted answers like any table they cannot read
  (`403 bq_path_access_denied` for a BigQuery path).
- **A direct BigQuery path to a table that any registered row puts under an
  access policy is refused for a non-admin** (`403 bq_path_policied`), even
  when the policied row is one the caller is not granted and they hold a
  grant on an unpolicied row over the same table. The refusal names only a
  row the caller is granted; query that registered name instead.

### Internal
- No Alembic revision. The chat-session binding helpers live in
  `app/auth/session_binding.py`.
