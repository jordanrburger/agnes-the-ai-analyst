# Source permissions: BigQuery passthrough

Agnes can read BigQuery in one of two **enforcement modes**, set on each
BigQuery source connection and, when one table needs something else, on that
table (see [Where the mode is set](#where-the-mode-is-set)):

| Mode | Who BigQuery sees | Who decides what a person may read |
|---|---|---|
| `service` (default) | the connection's service identity, for every request | Agnes alone: groups, grants, table access policies. Everyone with access to a table sees what the service identity sees. |
| `passthrough` | each person, under their own Google credential | BigQuery first (dataset and table IAM, policy tags, data masking, row access policies), then Agnes, which can only narrow. |

For a passthrough table, a person who may read one row of it in BigQuery gets
that one row through Agnes too, a masked column stays masked, and a column
protected by a policy tag the person cannot read is refused rather than
returned. Agnes's data paths keep no shared or materialized copy of
passthrough data (no snapshot, scan, materialized table or cache shared
between people) and never fall back to the service identity: every case they
cannot serve under the person's own credential is a structured refusal (see
[Refusals](#refusals)). What a person was shown does persist in places scoped
to that person, and three features can carry it on to other people; see
[Limits and trade-offs](#limits-and-trade-offs).

This page is the operator and user reference. The formal model is
[`formal/source_permissions/`](../formal/source_permissions/README.md).
Phase 1 covers BigQuery only.

## Where the mode is set

- **On a BigQuery source connection** (`config.enforcement_mode`, `service`
  or `passthrough`; unset reads as `service`):
  - the Data tab (`/admin/data-sources`): the BigQuery card shows the mode and
    changes it, and the BigQuery step of **+ Add source** sets it, storing the
    instance's default BigQuery connection when there is none yet;
  - `agnes admin connection mode <id> service|passthrough`;
  - `PUT /api/admin/source-connections/{id}` with a top-level
    `enforcement_mode` or with `config.enforcement_mode`, and
    `POST /api/admin/source-connections` with `config.enforcement_mode`.
- **On one table**, an override: `inherit` (the default), `service` or
  `passthrough`:
  - the BigQuery edit dialog and the register drawer on `/admin/tables`
    (the list shows each BigQuery table's effective mode);
  - `agnes admin register-table --enforcement-mode` and
    `agnes admin update-table --enforcement-mode`, and MCP
    `admin_register_table(enforcement_mode=…)`;
  - `enforcement_mode` on `POST /api/admin/register-table`, its `/precheck`
    and `PUT /api/admin/registry/{table_id}`.

  The override needs Postgres app-state. On the DuckDB backend every table
  reads as `inherit`, and writing any other value answers the typed
  `501 requires_postgres_backend`. Switching a connection to `passthrough`
  (creating one in that mode, or changing its mode) answers the same `501`
  on the DuckDB backend: the personal credentials and the record of what a
  stored result was built from live only in Postgres, so every passthrough
  read would be refused there.

A table's **effective mode** is, in order: its own override; else the mode of
the connection it is pinned to (`connection_id`); else the mode of the
default BigQuery connection; else `service`. Every read decides per table
from that value. Registry rows report `enforcement_mode` (the override, or
`null`), `inherited_enforcement_mode` (what `inherit` resolves to) and
`effective_enforcement_mode`.

The resolution fails closed, toward `passthrough`:

- a stored value that is neither `service` nor `passthrough` (only possible
  by hand: writes reject it with `422`);
- a table pinned to a connection that no longer exists or is not a BigQuery
  connection;
- a registry or connection list that cannot be read;
- two registered tables over the same physical BigQuery table with different
  modes: both read as `passthrough`.

The mode is read on every request; a change takes effect on the next one,
without a restart. There is no environment variable and no feature switch,
and the earlier instance-wide setting `data_source.bigquery.enforcement_mode`
is retired: Agnes ignores it, `/admin/server-config` hides a leftover value,
saving it answers `422 retired_key` (send `null` to remove it), and a value
still in `instance.yaml` logs a warning at startup.

Only the default BigQuery connection is queried. A table pinned to another
BigQuery connection takes that connection's mode, but still reads from the
default connection's project, or its own `bq_fqn`.

Three things have no table to decide from, so they turn on as soon as any
BigQuery connection or table is `passthrough`, including a passthrough
connection with no tables yet: the BigQuery data scope in the Google sign-in
consent, the BigQuery card on [My connections](/me/connections), and the
user guide's page on connecting a BigQuery account.

## Turning passthrough on

Prerequisites:

1. **Postgres app-state.** Personal source credentials and the chat-session
   origin live in Postgres only. On the DuckDB app-state backend the
   `/api/source-credentials` routes answer the typed `501
   requires_postgres_backend`.
2. **Google sign-in is configured** (`GOOGLE_CLIENT_ID` /
   `GOOGLE_CLIENT_SECRET`). Passthrough reuses that OAuth client; there is no
   second client and no new secret. On the client, add the redirect URI
   `https://<your-host>/api/source-credentials/callback` (built from the
   instance's public URL, which must be set) and, on a Google
   Workspace domain, mark the app **Trusted** so session control does not
   revoke the refresh tokens. Details:
   [`DEPLOYMENT.md` → BigQuery passthrough](DEPLOYMENT.md#bigquery-passthrough-per-user-google-credentials).
3. **Every person who will query has, in Google Cloud:** `roles/bigquery.jobUser`
   on the billing project Agnes uses (`data_source.bigquery.billing_project`,
   or `project` when unset) and read access to the data itself. Without the
   job role, every query is refused `protected_in_source` naming the billing
   project and the role. Results download through the BigQuery REST API,
   never the Storage Read API, which refuses a `cloud-platform.read-only`
   token; `roles/bigquery.readSessionUser` is therefore not needed.
4. **No `materialized` table would become passthrough.** A materialized table
   is a server-side copy, which passthrough forbids. A change that would make
   one passthrough (a connection's mode, a table's override, a table moved to
   another connection) is refused with `409 passthrough_blocked_by_materialized`
   naming the tables; unregister them, convert them to `remote`, or give them
   a `service` override first. If one reads as passthrough anyway (a
   hand-edited row, or a registration racing the change), it fails closed at
   run time: the materialize pass skips it (logged, recorded as skipped with
   reason `bigquery_passthrough`, audited `source_access.materialize_skipped`),
   every read of it (`/api/query`, scan, estimate, sample, download, the
   per-table MCP lookup) is refused `passthrough_path_unsupported`, and the
   manifest withholds its parquet.
5. **The analytics backend is not DuckLake with a DuckDB-file catalog.** That
   topology shares one DuckDB connection between the reader and the writer,
   and the writer holds the service identity. Making a connection or a table
   passthrough is refused with `409 passthrough_blocked_by_ducklake_file_catalog`;
   move the catalog to Postgres (`ducklake.catalog_dsn`) first. If a table
   reads as passthrough anyway (a hand-edited row, or the catalog changed
   afterwards), that DuckLake reader refuses **every** analytics read with
   `passthrough_path_unsupported` until the catalog moves or no table reads as
   passthrough, and readiness probes that read through that reader fail too.

Then set the mode where it belongs (above). Registering a `materialized`
table whose effective mode would be passthrough is refused
(`409 local_copy_forbidden`).

## Changing a mode

A change that moves any table from `passthrough` to `service` widens what
people can see, because BigQuery then answers with the service identity's
access instead of theirs. On a connection, every such change asks for
confirmation:

- creating, updating or deleting a BigQuery connection, and promoting or
  demoting the default one, answers `409 enforcement_mode_would_widen` with
  the `tables` it would widen, and writes nothing;
- resending with `confirm_widen: true` (on `DELETE`, `?confirm_widen=true`)
  applies it. `agnes admin connection add|mode|remove` take
  `--confirm-widen`, and the Data tab shows the tables and asks.

The audit row of the connection change (`source_connection.create`,
`.update`, `.delete`) records `enforcement_mode: {before, after}` and
`tables_widened`.

Moving the data project moves every table that names no project of its own
(no `bq_fqn`), and a table that read as passthrough only because it shared its
physical table with a passthrough row then reads as service. The data project
comes from the default BigQuery connection, or, while there is none, from
`data_source.bigquery.project` in the effective instance configuration
(`BIGQUERY_PROJECT` overrides both). The service views the extractor builds,
admin registration checks and the query guardrail all read it from the one
resolver, so the project the check reasons about is the project every table
reads. Every
save to `POST /api/admin/server-config` and `POST /api/admin/configure` works
out that project before and after the save, whatever shape the patch has
(setting the key, removing it or the whole `bigquery` block so the static
`instance.yaml` value applies again, or the setup wizard rewriting the block),
and runs the same before/after check when the two differ. A billing-only edit
never moves a table. Such a save answers `409 enforcement_mode_would_widen` with
the `tables` and writes nothing until resent with `confirm_widen: true`; the
settings page and the setup wizard show the tables and ask, and
`agnes admin config apply <file> --confirm-widen` sends it from the CLI. The
`instance_config.update` and `instance.configure` audit rows record
`tables_widened`. When Agnes cannot work out the data project on either side of
a change, it does not guess: the change counts as a move, every table that reads
as passthrough only through a shared physical table is listed as widened, and
the change still needs `confirm_widen`.

A write that changes the resolved data or billing project (a default BigQuery
connection created, edited, promoted or deleted, or a settings or setup-wizard
save while no default connection exists) queues a rebuild of the BigQuery
extract. Until it lands, the extract still names the old project, so every read
connection, the long-lived DuckLake reader included, compares the project the
extract attaches with the resolved data project on each read and withholds the
service BigQuery source while they differ: a query on a BigQuery service view
fails rather than read the old project. A data project Agnes cannot work out
withholds it too. The extract's own jobs and view queries bill to the resolved
billing project.

All of these writes, and every table write, take one lock in turn, so two
admins cannot each pass the check against a state the other is changing. A
write that cannot get the lock within 15 seconds answers
`409 enforcement_change_in_progress` and changes nothing; retry it.

A table edit asks the same way. A row can read as passthrough only because
another row reads the same physical table as passthrough, so an edit of one
table can widen others: unregistering the passthrough row, giving it a
`service` override, or re-pointing its `bucket`, `source_table`, `bq_fqn` or
`connection_id`. Every table write computes the effective mode of every
BigQuery row before and after the change, and when any row, the edited one or
another, would move from passthrough to service:

- `PUT /api/admin/registry/{table_id}` and `DELETE /api/admin/registry/{table_id}`
  answer `409 enforcement_mode_would_widen` with the `tables` it would widen,
  and write nothing;
- resending with `confirm_widen: true` (on `DELETE`, `?confirm_widen=true`)
  applies it. `agnes admin update-table` and `agnes admin unregister-table`
  take `--confirm-widen`, and the edit dialog, the row's Unregister action and
  bulk Unregister on `/admin/tables` show the tables and ask;
- the `update_table` / `unregister_table` audit row records `tables_widened`
  and `widened_tables`.

Registering a table never widens one: a new row only adds passthrough
targets. Registry rows carry `enforcement_shared_with`, the names of the
passthrough rows that share the row's physical table, and the edit dialog
says so: a row whose `inherit` resolves to passthrough because of them reads
"Inherit (Passthrough — shares its source with …)", and choosing `service`
there notes that the row still reads as passthrough until that table changes.
Changes that make tables passthrough run the checks under
[Turning passthrough on](#turning-passthrough-on) instead.

## Statements that read both modes

One statement runs under one identity. A `/api/query` statement that reads
passthrough and service BigQuery tables together is refused
`400 mixed_enforcement_unsupported`, with `passthrough_tables` and
`service_tables` naming them, before any credential is used or any job runs.
Split the query, or give the tables one mode. The check classifies the rows
the statement itself names (by catalog name or registered path, each already
grant-checked) by their full physical target, project included, so a service
row over a same-named table in another project is not drawn in. A refusal
names tables only when the caller may read every one of them; otherwise it
carries the reason without the lists. A snapshot of such a statement
(`agnes snapshot create --from-query`) answers `local_copy_forbidden`: a
snapshot of its passthrough part would be refused anyway.

## Service statements while any table reads as passthrough

While any BigQuery table reads as passthrough, a statement Agnes is about to
run under the service identity is checked twice before it runs. The check
covers the `/api/query` push-down and its policied form,
`agnes snapshot create --from-query` and the scan's `from_query`, hybrid
`register_bq` sub-queries, the materialize pass, and the statements sample
(`agnes describe`) and scan build over one registered table, so a service
view sampled or scanned over a passthrough base table is refused the same way
a query of it is. With no passthrough table anywhere, none of this runs and
service statements behave as before.

### No pipe syntax

While any BigQuery table reads as passthrough, every one of those service
paths, for admins too, refuses a statement that uses BigQuery pipe syntax
(`|>`) outside string literals and comments: `403
passthrough_path_unsupported` with the hint "Pipe syntax is not supported for
service-mode BigQuery queries on this instance". The parser Agnes uses rewrites
a pipe query into common table expressions, and for a pipe query after a
`WITH` clause (`WITH q AS (…) FROM dataset.view |> SELECT *`) that rewrite
drops the `FROM` table, so the first check below would never see it. Write the
statement as a standard `SELECT` instead. With no passthrough table anywhere,
pipe syntax runs as before.

### Catalog names only, for everyone but admins

Before either check, and before Agnes parses anything, a statement from a
non-admin that is about to run under the service identity must name BigQuery
objects only by their catalog names, the names `agnes catalog` lists. Agnes
alone turns a catalog name into a physical BigQuery path. The statement is
refused `403 passthrough_path_unsupported` (`found` says what was seen, the
hint says to use the catalog name) when, outside string literals and comments
(read by BigQuery's own lexical rules), it contains:

- a backtick, anywhere;
- a table reference of two or more parts (`dataset.table`,
  `project.dataset.table`, `bq.dataset.table`, a quoted or dashed variant)
  that is not a catalog name. A table reference is what follows `FROM`
  anywhere except inside a function call's parentheses (and except
  `IS [NOT] DISTINCT FROM`), `JOIN`, a comma in a `FROM` list, a pipe
  `|> JOIN`, and `TABLE`/`MODEL` arguments, in any subquery, CTE or
  parenthesised join; that includes a `FROM` that follows a `WITH` clause and
  a set operation such as `UNION DISTINCT FROM …`;
- a project number in such a reference.

Column references (`alias.column`), function calls (`ML.PREDICT(...)`,
`SAFE.f(...)`, `UNNEST(alias.field)`) and `EXTRACT(... FROM alias.column)` are
not table references and stay allowed. A correlated array path written as a
table (`FROM t, t.items`) is refused; write it `UNNEST(t.items)`. This covers
the `/api/query` push-down and its policied form, `agnes snapshot create
--from-query` and the scan's `from_query`, and the `where` of a scan or
estimate. Admins (an admin session whose credential reads all tables, never an
agent or co-session principal) keep physical paths; for them, hybrid
`register_bq` and materialized SQL, the two checks below decide.

1. **What the statement names.** Agnes parses the exact text it is about to
   send (BigQuery dialect) and collects every table or view it names,
   including inside subqueries and CTE bodies; CTE names are not objects.
   Comments, backticks and letter case do not change the result: a two-part
   `dataset.table` resolves against the project the job runs in, as BigQuery
   resolves it. Each name is matched to registry rows by physical location
   (project, dataset, table). Naming any object that reads as passthrough,
   a table or a view, stops the statement here. So does text Agnes cannot
   parse: more than one statement, anything but a query, legacy SQL, an
   escape sequence inside a quoted name, or syntax the parser does not know.
   Every part of a name must be a plain BigQuery identifier: a project ID
   that starts with a letter and holds letters, digits and dashes (a
   domain-scoped `example.com:project` is read as one project). A project
   number is refused: BigQuery resolves it to the same project, but the
   registry knows projects by ID. A dataset holds letters, digits and
   underscores, and a table
   of letters, marks, digits, connectors, dashes and spaces, with an optional
   trailing `*` wildcard. Anything else stops the statement, including the
   snapshot decorator `table@<time>`, the partition decorator `table$<id>`,
   more than three parts, and a parameter or other non-name in a table's
   place. A one-part name that is not a common table expression in scope is
   refused too: no service path sets a default dataset, so such a name is
   either an error in BigQuery or a table the parser lost. So is a parse that
   contains names the statement does not (the parser's own `__tmp` rewrites),
   and a parse that is missing a table found at a table position of the text
   by the lexical rules above. Only a table-valued function call (`dataset.fn(...)`,
   `ML.PREDICT(...)`) is not matched by name; its tables are the second
   check's. A dotted name joined without `ON` after a range variable of the
   same first part (`FROM t AS fin, `` `fin.v` ``) is read as the table path
   BigQuery reads it as, never as a correlated array; a CTE name hides a
   table only inside the query that defines it.
2. **What BigQuery reads.** Agnes dry-runs the statement as the service
   identity and checks BigQuery's `referencedTables`. That list holds the
   base tables behind views, wildcards and routines, never a view itself. If
   one of them is the physical location of a passthrough row that is a
   BigQuery table (or whose object type Agnes cannot determine), the
   statement stops. Tables nobody registered are allowed, as they are with no
   passthrough table at all.

| Finding | Answer |
|---|---|
| no passthrough object named, no passthrough base table read | runs as the service identity, including over tables nobody registered |
| a passthrough object, and no registered service object | `403 passthrough_path_unsupported` with `tables`: query it by its registered name, on its own |
| passthrough and service objects | `400 mixed_enforcement_unsupported` |
| text Agnes cannot parse | `403 passthrough_path_unsupported`; nothing is sent to BigQuery |
| no table list from the dry run (a script, 50 or more tables where BigQuery's list is incomplete, or no statement type) | `403 passthrough_path_unsupported` |
| the dry run fails | `passthrough_path_unsupported`, never a server error: `400` with `bigquery_error` holding BigQuery's message when BigQuery rejected the statement itself, `403` otherwise; nothing runs |

Matching a passthrough row ignores letter case, so a differently cased name
is treated as the passthrough object (over-refusing rather than under).
Matching a service row is exact, as BigQuery's names are. When the data
project cannot be resolved, a row without its own `bq_fqn` matches a
reference to its dataset and table in any project; this applies to the
check above and to two rows sharing one physical table.

The object type of a passthrough row (table or view) comes from BigQuery's
table metadata, read with the service client, only for a row the dry run
actually matched. A table answer is cached per process until the set of
passthrough rows changes; a view answer is never cached, so a view replaced by
a table under the same name is checked as a table at once. When the service
identity cannot read that metadata, the row counts as a table.

What this means in practice, measured against the sandbox project:

- **A service view and a passthrough view over the same base table** both
  work: the service view reads that table under the service identity, which
  is the admin's authorized-view choice. A service view over a passthrough
  *table* is refused, because the dry run reports that table.
- **A service view over tables nobody registered runs.** The service
  identity needs read access to those base tables for the dry run.
- **A passthrough view named by its physical path**, in any spelling, next
  to a service table is refused `mixed_enforcement_unsupported`, although the
  dry run reports only the view's base tables.
- **Persistent functions and table functions are reported as the tables
  their bodies read** (`referencedRoutines` lists the routines), so a routine
  over a passthrough table is refused at the second check.
- **`INFORMATION_SCHEMA` views are reported as tables**, for example
  `<project>.region-us-central1.INFORMATION_SCHEMA.JOBS_BY_USER`. They are
  metadata, not passthrough rows, so this check allows them; `/api/query`
  refuses them earlier, in every mode (`400`, catalog and metadata views are
  not allowed). A hybrid sub-query (admin only) or a materialized table's SQL
  that names one, or that BigQuery reports reading one, is refused
  `passthrough_path_unsupported`, because the `JOBS` views show other
  people's passthrough statements.
- **Wildcard tables are refused by BigQuery** over tables with row access
  policies, and over views (a prefix may not match a view). Otherwise a
  wildcard that covers a passthrough table is refused at either check.
  `/api/query` refuses a backtick path to anything unregistered before asking
  BigQuery: a wildcard, a routine (`bq_path_not_registered`).

## Connecting your own Google account

Each person connects once. Signing in to Agnes with Google connects
automatically: while any BigQuery connection or table is passthrough, the Google sign-in consent also asks for the
BigQuery scope (`https://www.googleapis.com/auth/cloud-platform.read-only`)
with offline access, and the sign-in callback stores the credential under the
same rules as the connect flow below. Sign-in does not force the consent
screen: Google returns a refresh token on the first grant of the scope, and
again on the first sign-in after a Disconnect (which revokes the grant). This
was verified live: a sign-in with passthrough on stored the credential with
its refresh token, a BigQuery query ran as the person, and a forced refresh
succeeded. A sign-in without a refresh token leaves an existing credential
untouched. If the person unticks the BigQuery box, Google may still return a
refresh token for the remaining scopes, but the granted scopes lack the
BigQuery one, so nothing is stored. If the scope was not granted, no refresh
token came back and none is stored yet, or the Google identity does not match
(audited `connect_refused`, `identity_mismatch`), sign-in still succeeds and
the person stays unconnected. A failure to store the credential never fails
the sign-in. If Google refuses the sign-in request itself because of the
BigQuery scope (`access_denied`, `admin_policy_enforced`, `consent_required`
or `invalid_scope` on the callback, for example when Workspace blocks the
scope for an untrusted client), Agnes retries the sign-in once with only
`openid email profile`, so the person still signs in and can connect later.
A second refusal fails the sign-in as before; the retry never loops. Sign-in revokes nothing. People who sign in another way, and
anyone reconnecting, use the explicit connect flow:

- **Web:** [My connections](/me/connections) → the BigQuery card →
  **Connect Google account**. The card shows *Connected*, *Expired* or *Not
  connected*, the connected account, and a **Disconnect** button.
- **CLI:** `agnes sources connect bigquery` prints the connect URL and, in a
  terminal, opens it and waits. `agnes sources status [--json]` and
  `agnes sources disconnect bigquery` complete the set.
- **MCP:** `source_credentials_status` (read-only; connecting needs a browser,
  and disconnecting is deliberately not an agent action).
- **From a refusal:** `credential_missing` and `credential_expired` carry a
  `connect_url`, which an agent passes on to the person.

Google asks for consent to `openid`, `email` and
`https://www.googleapis.com/auth/cloud-platform.read-only` with offline access.
The callback requires the Google account's verified email to equal the
person's Agnes email (case-insensitive); otherwise nothing is stored and the
page shows `identity_mismatch`. The tokens are stored encrypted with the
instance vault key, are never returned by any API, and are never logged.
Disconnecting deletes them and revokes the grant at Google (best effort).
Reconnecting replaces the stored tokens and revokes nothing: Google's revoke
ends the person's whole grant to the client, which would kill the tokens just
stored.

Start the connect flow on the instance's canonical host. A browser that
arrived through a `DOMAIN_ALIAS` name holds its session cookie on the old host,
and the callback on the canonical host does not see it.

## How a passthrough read runs

- For every request Agnes resolves the **person** behind it (see
  [Who counts as a person](#who-counts-as-a-person)), fetches that person's
  own access token, refreshing it when it expires within 60 seconds, and
  builds a fresh BigQuery client for that one request. Nothing person-scoped is
  cached in a process-wide client, the BigQuery DuckDB session pool, the
  analytics connection or the DuckLake reader.
- The statement runs through BigQuery `jobs.query`. The consent scope is
  read-only, which `jobs.insert` refuses, so passthrough has no dry run and no
  byte estimate before execution. Instead BigQuery enforces
  `maximumBytesBilled` = `data_source.bigquery.bq_max_scan_bytes` (default
  5 GiB); a query over the cap answers `400 remote_scan_too_large` with no
  snapshot suggestion. Setting `bq_max_scan_bytes` to `0` disables the cap,
  and passthrough then has no per-query cost bound at all. The daily byte
  quota is still checked before the query and charged from the job's
  statistics afterwards.
- Every passthrough job is bounded by `data_source.bigquery.query_timeout_ms`
  (default 600 000 ms; `0` disables it); a shorter deadline from the caller
  (artifact live data) wins.
- BigQuery withholds byte statistics for queries over tables with row access
  policies. Such a query charges nothing to the daily quota and is recorded
  with `bytes_scanned: null`, never `0`; the per-query cap still applies.
- An expired credential or a revoked grant is `credential_expired`:
  - when Google refuses a refresh as revoked (`invalid_grant`), Agnes marks
    the stored credential expired and writes
    `source_access.token_refresh_failed`;
  - when BigQuery rejects the token during a read (401, invalid credentials,
    or a refresh error from the Google client), Agnes marks the credential
    expired and writes `source_access.credential_rejected`.

  Both marks are a compare-and-set on the credential generation the read
  used, so a credential the person reconnected in the meantime survives. Both
  start a 60-second cooldown for that credential generation, kept in memory by
  each server process (another process or replica does not see it), during
  which that process refuses it `credential_expired` even if the mark could
  not be written, and
  an expired credential is refused without calling Google or BigQuery until
  the person reconnects. A transient
  refresh failure (Google unreachable) writes `token_refresh_failed` without
  marking anything; the person gets `source_unavailable` or, while the old
  token is still valid, their answer.
- A statement that mixes a passthrough table with another source (a local
  table, another engine) is refused `cross_source_passthrough_unsupported`:
  the join would need the service identity's ATTACH. One that mixes it with a
  service BigQuery table is refused `mixed_enforcement_unsupported` (above).
- A passthrough table gets no view in the server's analytics database, and
  the analytics readers refuse a statement that names one
  (`passthrough_path_unsupported`), so the service identity's BigQuery
  attachment, which stays loaded while any service table needs it, cannot
  read it. When every BigQuery table reads as passthrough, the attachment is
  not loaded at all.

### Stored results computed under the service identity

A materialized parquet of a `service` table, a shared artifact snapshot and a
service-mode viewer cache entry each record the BigQuery tables they were
built from: the base tables the service dry run reported and the objects the
statement named, by physical location. The record is taken from the dry runs
the build already makes; with no passthrough table anywhere, the materialize
pass and an artifact refresh dry-run the statement once more to take it. While
any BigQuery table reads as passthrough, such a result is not served when one
of the recorded tables is now the physical location of a passthrough row, or
when it has no record (stored before this check existed, built when a dry run
failed or could not list its tables, or on the DuckDB app-state backend,
which keeps no record). A result that read no BigQuery table is unaffected.

A shared or viewer query over `materialized` BigQuery tables runs on the
local parquet, so no dry run happens. Its record is the union of those
materialized tables' own records (plus the dry run's, if it also read a
`remote` BigQuery table), and it is unknown when any of them is. While the
query is served, each materialized table it reads must itself still be
servable. The refusal's hint says "Refresh it" only when a refresh can clear
it, that is when the result simply has no record yet; when a recorded table
now reads as passthrough, or a materialized input has no record, the hint says
a refresh cannot rebuild it. A throttled refresh's answer withholds the row
counts, truncation flags and errors of withheld results the same way the data
listing does.

| Stored result | When withheld |
|---|---|
| Materialized parquet | download, `check-access`, scan, estimate, sample, stored profile, `/api/query` and the MCP per-table lookup (`POST /api/mcp/query-table/{id}`) refuse `passthrough_path_unsupported`; the analytics readers (legacy and DuckLake) carry the table in the same protected set as a passthrough table, so any other read through them, hybrid queries included, is refused too, and the admin effective-access view does not count its rows. The manifest marks it `server_only` and `source_passthrough`, so `agnes pull` deletes the local copy. The materialize pass clears the record before it runs, so a run that is refused or fails leaves the old parquet withheld rather than served |
| Shared artifact snapshot | refused `passthrough_path_unsupported` on the reader host, public and password links, REST and MCP; the data listing withholds its counts. The next refresh rebuilds it, or is refused if the statement still reads passthrough data |
| Viewer cache entry (service mode) | not served; the viewer's next refresh recomputes it |

The record is Postgres-only (`artifact_data_snapshots.source_bases` and the
`materialized_result_bases` table, migration `0189_stored_result_bases`, joined
to the rest of the chain by the empty merge revision
`0197_merge_stored_result_bases`).

### Which paths serve passthrough data

The paths below decide per table: a service table keeps its usual behaviour,
whatever mode its neighbours have.

| Path | For a passthrough table |
|---|---|
| `POST /api/query`, `agnes query`, MCP `query` | runs as the person |
| Artifact live data, viewer mode | runs as the viewer |
| Data apps in viewer identity | run as the viewer (refused inside a refused session, below) |
| `GET /api/v2/sample/{table_id}` (`agnes describe`, MCP `describe`) | runs as the person; a billed `jobs.query` with the same cap, never cached |
| `POST /api/v2/scan`, `/api/v2/scan/estimate`, `agnes snapshot create`, `agnes query --remote --auto-snapshot` | refused `local_copy_forbidden`: a snapshot is a copy |
| Artifact live data, shared (owner) mode | refused `passthrough_path_unsupported` when the artifact reads a passthrough table: shared data needs a service account (a later phase); use viewer mode. A snapshot stored before the change is refused too, on the reader host, public and password links, REST and MCP, and the reader host's data listing (`GET /p/{share_id}/data`) withholds its row counts, truncation flags and errors |
| Artifact viewer-mode cache | an entry cached while the artifact's tables read as `service` is not served once one of them reads as passthrough; the viewer's next refresh recomputes it as the viewer |
| A `materialized` BigQuery table that reads as passthrough (only present if the write check was bypassed) | not materialized; every read refused `passthrough_path_unsupported`, including its stored profile (`agnes explore`), re-profiling and the access-policy builder's sample values; a shared artifact over it is refused like one over a remote table |
| Data apps in owner identity, agent PATs | refused `principal_unresolvable`: a service credential, not a person |
| `POST /api/mcp/query-table/{id}` | refused `passthrough_path_unsupported`; use `/api/query` or MCP `query` |
| `POST /api/query/hybrid` with `register_bq` | a sub-query that reads a passthrough table or `INFORMATION_SCHEMA` is refused `passthrough_path_unsupported`; service sub-queries run, checked as under [Service statements](#service-statements-while-any-table-reads-as-passthrough). If the modes cannot be read, every `register_bq` is refused |
| Admin access-policy preview (`/policy/preview`, `/preview-groups`, `/preview-matrix`) | refused; preview runs under the service identity. Run `agnes query` (or ask in chat) as that user |
| `agnes pull` (and `agnes update`) | removes local copies of BigQuery data; see below |
| Schema and catalog metadata (`/api/v2/schema`, catalog pages) | still the service identity in Phase 1: metadata, not rows |

`/api/query/hybrid` additionally refuses, in every mode, any statement that
calls `bigquery_query`, `bigquery_scan`, `query` or `query_table`, because a
SQL string built at run time cannot be checked.

### Local copies on analysts' machines

The manifest marks every passthrough table the caller may read
(`source_passthrough: true` on its entry, and a top-level
`source_passthrough: {"bigquery": [ids and names]}`, absent when there are
none), and withholds the parquet of a `materialized` one. On its next run `agnes pull` (also run by
`agnes update` at session start) deletes:

- local parquets of those tables;
- snapshots of those tables;
- on the first pull that sees a passthrough table, every snapshot it cannot
  attribute to a table in the manifest, such as one made with
  `agnes snapshot create --from-query`, because it may hold BigQuery rows.
  Later pulls leave unattributed snapshots alone: BigQuery snapshots are
  refused from then on, so a new one comes from another source.

It prints one line naming what it removed, listing the snapshots it could not
attribute separately, since those may have come from another source. The same
names appear in `agnes pull --json` (`passthrough_removed`, with the
unattributed ones also in `passthrough_unattributed`), the `agnes update` run
report and the stdio MCP `pull` result. Copies made outside the workspace (an export, a
CSV, a file an agent wrote) are not found; neither is anything on a machine
that never runs the CLI again.

## Who counts as a person

A passthrough read needs exactly one person. These are refused
`principal_unresolvable`:

- service accounts and system identities;
- agent PATs and hosted data-app (`data-app:<slug>`) tokens;
- users authenticated by the Keboola `X-StorageApi-Token` header;
- an admin using view-as;
- a co-session (shared) credential.

A plain user PAT and a browser session are the person. An agent run by
someone other than its owner reads with the **running** person's credential;
a scheduled run reads as the schedule's owner.

### Chat sessions

Every chat session records the credential that started it. Reads inside a
session whose origin is refused answer `principal_unresolvable` with a
`session_origin` field and a hint:

| Origin | Passthrough reads |
|---|---|
| web chat (`session`), user PAT (`user_pat`), schedule (`schedule`), a Slack direct message or a person's own Slack thread (`slack`) | allowed, as the person |
| started by an agent PAT (`agent_pat`) | refused |
| routed or service Slack thread (`slack_routed`), which answers everyone in a channel as the agent's owner | refused; ask in a direct message |
| driven by anyone other than the person who started it (`foreign_driver`) | refused from then on, including the starter's own later turns |
| started by an agent webhook trigger (`webhook`) or an artifact watch (`artifact_watch`) | refused; nobody is asking in person. Ask the question yourself in a new conversation |
| service credential (`service`) | refused |
| sessions from before this release: agent-API sessions, and Slack threads | refused (unknown origin fails closed); other older sessions read as their owner |

The origin only moves toward refused: an agent PAT that posts a turn,
approval or answer into a person's session marks it `agent_pat`, and it stays
so. A delegated child session inherits its parent's origin.

Related guards:

- A credential minted for one chat session cannot drive a different session
  (`403 session_credential_mismatch` on messages, approvals, questions, chat
  tickets and join tickets).
- The artifact reader-host handoff and embed codes refuse chat-session and
  MCP-connector tokens (`403 handoff_needs_session`,
  `403 embed_codes_interactive_only`); open the artifact in your own browser.
- A viewer-identity data app previewed from inside a refused session is
  refused, and the viewer token carries the session so a session refused later
  is refused at read time too.
- Artifact viewer-mode data backed by BigQuery, cached rows included, is
  checked against the session before it is served.

## Refusals

Every refusal has the same shape (HTTP 403 unless noted):

```json
{"reason": "<code>", "connection": "bigquery", "hint": "<next step>", "...": "extra fields"}
```

REST returns it as `detail`; the CLI and MCP tools show the reason and the
hint. Each refusal returned to an API caller writes a `source_access.refused`
audit row. Two places consume a refusal without that row: a data-app
WebSocket closes with code 4403, and chat selection grounding drops the
query.

| Reason | When | Next step |
|---|---|---|
| `credential_missing` | the person never connected | connect (`connect_url` in the body), then retry |
| `credential_expired` | the grant was revoked or killed by session control, or BigQuery rejected the token during a read | reconnect (`connect_url`), then retry |
| `principal_unresolvable` | no single person behind the request (service credential, agent PAT, refused chat session, view-as) | make the request as a signed-in person, or start a new conversation of your own |
| `identity_mismatch` | at connect: the Google account is not the Agnes account (shown on [My connections](/me/connections) as `connect_error=identity_mismatch`, not as a JSON body) | connect the Google account that matches your sign-in |
| `cross_source_passthrough_unsupported` (400) | a passthrough table mixed with another source in one statement | query the BigQuery tables on their own |
| `mixed_enforcement_unsupported` (400) | passthrough and service BigQuery tables in one statement; `passthrough_tables` and `service_tables` name them | split the query, or ask an admin to give the tables one mode |
| `local_copy_forbidden` | a snapshot, scan or estimate of passthrough data (409 when registering a `materialized` table that would read as passthrough) | use `agnes query`; results are not stored on your machine |
| `passthrough_path_unsupported` | a path that would read a passthrough table as the service identity (per-table MCP lookup, hybrid registration, policy preview, shared artifact data, a `materialized` BigQuery table, a DuckLake file catalog, a statement the analytics reader would serve), or a service statement BigQuery reports reading one (`tables` names it) or cannot list the tables of | the hint names the supported path |
| `protected_in_source` | BigQuery denied the read; `object` names the table, `columns` the policy-tagged columns, `required_role` a missing project role | drop the named columns (`SELECT * EXCEPT (…)`), or ask the data owner for access |
| `source_unavailable` (502) | BigQuery or Google's token endpoint could not be reached, or another request's refresh of the same credential did not finish in time; or Google refused the read because the connection's scope does not cover it (`ACCESS_TOKEN_SCOPE_INSUFFICIENT`, hint says so) | retry later; for a scope refusal ask the administrator, reconnecting does not help |

`protected_in_source` is what lets an agent recover from a `SELECT *` over a
policy-tagged column: the body names the column, and the retry with
`EXCEPT (…)` returns the rows the person may see.

Admin writes that change a mode answer `409` with the same shape:
`passthrough_blocked_by_materialized` (`tables`),
`passthrough_blocked_by_ducklake_file_catalog`,
`enforcement_mode_would_widen` (`tables`; resend with `confirm_widen`), and
`enforcement_change_in_progress` (another such write is being saved; retry).
See [Changing a mode](#changing-a-mode).

A refusal of a direct table path (`bq_path_*`, `sf_path_*`, `kbc_path_*`,
`databricks_access_denied`, `dbx_path_policied`) names a registered table only
when the caller is granted it. A path that reaches a table carrying an access
policy is matched on its full physical target (project, dataset and table) and
against the caller's granted rows only: an ungranted policied row elsewhere
neither blocks the caller's own table nor appears in the answer. A policy that
fails on a table the caller is not granted answers like any table they cannot
read (`403 bq_path_access_denied` for a BigQuery path), never with that table's
id.

## Limits and trade-offs

- **No shared or materialized copies.** Snapshots, scans and `materialized`
  BigQuery tables are unavailable. Large analyses run in BigQuery, bounded by
  the per-query cap.
- **What a person was shown persists per person.** Passthrough reads are
  not copied anywhere shared, but these person-scoped stores keep them:
  - **Chat history.** The rows a person was shown stay in the tool results
    of their chat messages on the server. Later BigQuery revocations do not
    remove them.
  - **Server-side session corpora.** Session analysis and other features
    that read chat history read these rows as well.
  - **The per-viewer artifact cache.** Viewer-mode live data is cached per
    viewer for two refresh intervals of the artifact. Until the entry
    expires it can still be served to that viewer, even after BigQuery
    revoked them.
  - **Uploaded Claude Code transcripts.** `agnes push` uploads them, and
    they can hold a person's passthrough results. This is an accepted limit
    of this phase.
- **Three features can carry one person's rows to other people.** None is
  refused in this phase; tracking where a row came from (provenance) is a
  later phase:
  - **Agent memory notebooks.** An agent run by someone other than its
    owner reads as that person; with `memory_write_mode` `auto` or `propose`
    the run can write a note holding those rows, and active notes are put
    into every later run of the agent, for the owner and every other caller.
  - **Published artifacts and static content.** An agent can build an
    artifact from the person's rows in their session and publish it to
    groups or a public link.
  - **Shared and co-driven conversations.** Tool results hold the rows the
    starter was shown; everyone the conversation is shared with sees them.
- **Any rejected token forces a reconnect.** A 401 during a read expires the
  credential even when the access token only lapsed mid-query and the refresh
  token was still good; a refresh does not change the generation, so a fresh
  token another request just obtained is expired with it.
- **No pre-execution estimate.** The cost guard is BigQuery's own
  `maximumBytesBilled`. A sample bills a real query.
- **No cross-source joins** with a passthrough table in one statement, and no
  statement that reads passthrough and service BigQuery tables together.
- **A service view over a passthrough table is refused.** BigQuery reports a
  view as its base tables, so a service view cannot serve a table that reads
  as passthrough. A service view over another passthrough *view*'s base
  tables is allowed (authorized-view pattern).
- **One BigQuery project is queried.** A table pinned to a non-default
  BigQuery connection takes that connection's mode but reads the default
  connection's project or its own `bq_fqn`.
- **No shared identity.** Shared artifact live data, owner-identity data
  apps, agent PATs and routed Slack threads cannot read passthrough BigQuery
  until service accounts granted by an admin arrive in a later phase.
- **Schema metadata** is still read under the service identity, so table and
  column names are visible to anyone Agnes grants the table to.
- **Viewer-identity data apps** run their author's code with the viewer's
  credential. That is inherent to viewer mode; publish only apps you trust.
- **Daily byte quota** under-counts queries over row-level-security tables,
  because BigQuery does not report their bytes.
- **Non-admins name tables by catalog name** on the service path while any
  table reads as passthrough: backticks, multi-part table names and project
  numbers are refused, and so is a correlated array path written as a table.
- **Some BigQuery syntax is refused on the service path** while any table
  reads as passthrough, because the parser does not know it: `APPENDS`,
  `CHANGES`, `ML.EVALUATE`, `ML.TRANSFORM`, `ML.ENTITY_FEATURES_AT_TIME`,
  `OBJ.FETCH_METADATA`, `EXTERNAL_OBJECT_TRANSFORM`, and a table-valued
  function given a `TABLE x` argument it cannot read.
- **Results stored before passthrough was turned on are withheld** until the
  next materialize or refresh records what they were built from.

## Audit

| Action | Written when |
|---|---|
| `source_access.connect` / `source_access.connect_refused` | a person connected, or a connect callback or Google sign-in was refused for a security reason; `params.source` on `connect` is `connect` or `google_sign_in` |
| `source_access.disconnect` | a person disconnected |
| `source_access.token_refresh_failed` | a refresh failed: a revoked grant (the credential is marked expired) or a transient failure (nothing is marked) |
| `source_access.credential_rejected` | BigQuery rejected the person's token during a read; `params.marked` says whether the credential was marked expired (false when a reconnect won the race or the write failed) |
| `source_access.materialize_skipped` | the materialize pass skipped a `materialized` BigQuery table because it reads as passthrough |
| `source_connection.create` / `.update` / `.delete` | a BigQuery connection change; `params.enforcement_mode` holds `{before, after}` when the mode changed, `params.tables_widened` how many tables moved from passthrough to service |
| `instance_config.update` / `instance.configure` | a `/admin/server-config` save or a `/api/admin/configure` call that moved the BigQuery data project and tables from passthrough to service (confirmed with `confirm_widen`) also records `params.tables_widened` |
| `update_table` / `unregister_table` | a table edit or unregistration that moved tables from passthrough to service (confirmed with `confirm_widen`) also records `params.tables_widened` and `params.widened_tables` |
| `source_access.refused` | any refusal above |

A passthrough query's `query.remote` row carries `credential: "delegated"`,
the BigQuery job id and the bytes billed.

## Verification

`tests/e2e/source_permissions/test_bigquery_passthrough_e2e.py` runs against a
provisioned sandbox project (five persona service accounts, row access
policies, policy tags, masking and authorized views; scripts under
`docs/superpowers/maps/source-permissions/sandbox/bigquery/`). It checks every
persona against the expected matrix, the `SELECT *` → `EXCEPT` recovery, 60
concurrent mixed queries from all personas on eight threads with no cross-persona
result, and an expired credential refused without touching the service
identity. With a second and third BigQuery connection (one `service`, one
`passthrough`) it also checks: a statement over both modes refused before any
job runs; a passthrough table under a `service` default read as each person;
a service view over an unregistered base table, and one sharing its base
table with a passthrough view, run on the service identity; a passthrough
view named by its physical path next to a service view refused in three
spellings; a project number in place of the project ID refused in three
spellings (after a live dry run proves BigQuery resolves it); a backticked
path after a range variable of the same name refused as the table BigQuery
reads; a non-admin reading a service view by its catalog name, and refused for
physical paths; a service view over a passthrough base table refused, both when the
statement names that table and when only the dry run reports it (with a live
object-type lookup); and a wildcard path refused. The service identity there is the `shared` persona with the
`cloud-platform` scope, since the service path dry-runs. It runs only when `AGNES_E2E_BQ_SANDBOX_PROJECT` names the sandbox
project (`AGNES_E2E_BQ_SANDBOX_LOCATION` defaults to `us-central1`) and mints
persona tokens through the IAM Credentials `generateAccessToken` call with the
production scope, `cloud-platform.read-only`, authorized by the controller's
`gcloud auth print-access-token` (the controller needs
`roles/iam.serviceAccountTokenCreator` on the persona accounts).
