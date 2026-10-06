# Source permissions: BigQuery passthrough

Agnes can read BigQuery in one of two **enforcement modes**, set on each
BigQuery source connection and, when one table needs something else, on that
table (see [Where the mode is set](#where-the-mode-is-set)):

| Mode | Who BigQuery sees | Who decides what a person may read |
|---|---|---|
| `service` (default) | the connection's service identity, for every request | Agnes alone: groups, grants, table access policies. Everyone with access to a table sees what the service identity sees. |
| `passthrough` | each person, under their own Google credential | BigQuery first (dataset and table IAM, policy tags, data masking, row access policies), then Agnes, which can only narrow. |

For a passthrough table, BigQuery's own permissions are to decide what each
person reads: one row they may read in BigQuery is one row they get through
Agnes, and a masked column stays masked. This release adds the modes and the
fence that keeps the service identity away from passthrough data; reading a
passthrough table under the person's own credential is not part of it yet.
Until it is, every Agnes path refuses a passthrough table, and none falls back
to the service identity: the paths that read live answer
`409 passthrough_reads_unavailable`, and the paths that would copy or share the
data answer as listed under
[Which paths serve passthrough data](#which-paths-serve-passthrough-data).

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
  on the DuckDB backend.

A table's **effective mode** is, in order: its own override; else the mode of
the connection it is pinned to (`connection_id`); else the mode of the
default BigQuery connection; else `service`. Every read decides per table
from that value. Registry rows report `enforcement_mode` (the override, or
`null`), `inherited_enforcement_mode` (what `inherit` resolves to) and
`effective_enforcement_mode`.

Two registered tables over the same physical BigQuery table with different
modes both read as `passthrough`.

### One snapshot per request

A request decides every BigQuery table's mode from one snapshot: the BigQuery
registry rows, the BigQuery connections and the default connection, read
together in one read-only `REPEATABLE READ` Postgres transaction, with the
data project worked out from that same default connection. A decision never
combines a state from before an admin change with one from after it, and a
table's own row always comes from the snapshot, never from a copy the caller
read earlier. A trigger on `table_registry` and `source_connections` bumps a
counter (`bigquery_enforcement_epoch`) on every write to a BigQuery row or
connection, whoever makes it. Each process keeps its last snapshot and reuses
it while that counter, `BIGQUERY_PROJECT` and the `data_source.bigquery`
project settings are unchanged, so deciding costs one small read per request
and a change takes effect on the next request, without a restart. On the
DuckDB app-state backend, where no table can read as passthrough, the same
inputs are read without the transaction.

### When a mode cannot be worked out

Agnes does not guess a mode, in either direction. The mode is
**unresolvable** when the registry, the connections or the
`data_source.bigquery` settings cannot be read, when a stored value is
neither `service` nor `passthrough` (only possible by hand: writes reject it
with `422`), when a table is pinned to a connection that no longer exists or
is not a BigQuery connection, and for every table sharing its physical table
with such a row. Then:

- a read of an affected table answers `503 enforcement_unresolvable` with
  `Retry-After` and runs nothing;
- a write that changes a mode answers `503 enforcement_unresolvable` and
  writes nothing only when the registry, the connections or the
  `data_source.bigquery` settings cannot be read at all. One broken table or
  connection does not block other writes: they go through, and the broken row
  counts as passthrough when Agnes decides whether a write widens access, so
  moving a table away from an unknown mode, including the write that repairs
  it to `service`, asks for `confirm_widen`. It does not count as passthrough
  for the checks on turning passthrough on: repairing it to `passthrough` is
  refused exactly as from `service` (a `materialized` table, a DuckLake file
  catalog, the DuckDB app-state backend), and the audit records the mode
  before as `null` with the cause;
- `GET /api/sync/manifest` answers the same `503` when the modes cannot be
  read, and also to every user who can see a broken BigQuery table, until an
  admin fixes that row: `agnes pull` then changes nothing locally, for that
  user's other tables too. The materialize pass skips the BigQuery tables it
  cannot decide;
- the analytics readers refuse statements that read BigQuery on that request,
  and the long-lived DuckLake reader keeps its connection, so queries already
  running are not cut off;
- `/api/admin/registry` and the source-connections list show the mode as
  `null` with `enforcement_error` naming the cause (`registry_unreadable`,
  `connections_unreadable`, `invalid_stored_mode`, `connection_not_bigquery`,
  `project_unresolvable`).

A stored value that is not a mode, or a pin to a connection that is not a
BigQuery connection, is configuration and stays unresolvable until an admin
sets the mode or the pin again. There is no environment variable and no feature switch,
and the earlier instance-wide setting `data_source.bigquery.enforcement_mode`
is retired: Agnes ignores it, `/admin/server-config` hides a leftover value,
saving it answers `422 retired_key` (send `null` to remove it), and a value
still in `instance.yaml` logs a warning at startup.

Only the default BigQuery connection is queried. A table pinned to another
BigQuery connection takes that connection's mode, but still reads from the
default connection's project, or its own `bq_fqn`.

## Turning passthrough on

Prerequisites:

1. **Postgres app-state.** The modes are written only there (see above).
2. **No `materialized` table would become passthrough.** A materialized table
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
3. **The analytics backend is not DuckLake with a DuckDB-file catalog.** That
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

A connection or table write that changes which tables read as passthrough
queues the same rebuild (the `analytics-rebuild` job on a role-split
deployment), so the analytics database drops the view of a table that became
passthrough without waiting for the next sync; until it lands, the readers
refuse statements that name that table.

All of these writes, and every table write, take one lock in turn, so two
admins cannot each pass the check against a state the other is changing. A
write that cannot get the lock within 15 seconds answers
`409 enforcement_change_in_progress` and changes nothing; retry it. The lock
is held across processes and replicas. A connection edit reads the stored
connection only once it holds the lock, so an edit that does not touch the
mode keeps a mode another admin changed meanwhile. Every `server-config` or
setup-wizard save that touches `data_source.bigquery` takes it too, as does
seeding the first BigQuery connection at startup, which never changes which
connection is the default once one exists.

Writers that are not admin edits cannot turn a BigQuery table into something
else: a registration of another source type under a BigQuery table's id (a
data app's table, a collection upload, an internal table, a connector's
discovery) answers `409 table_id_taken` and leaves the BigQuery row as it was.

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
| a statement larger than 256 KiB | `403 passthrough_path_unsupported` ("too large to verify"); nothing is sent to BigQuery |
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
- **The same rule holds on every path that reads a service table**, not only
  the push-down: a statement DuckDB joins locally (with a local table, or one
  only DuckDB can run), a snapshot from a query, the per-table MCP lookup
  (`POST /api/mcp/query-table/{id}`), the admin access-policy preview and a
  hybrid statement's main SQL. Before any of them reads a service BigQuery
  table, Agnes dry-runs `SELECT 1` from that table's physical path under the
  service identity and refuses (`400 mixed_enforcement_unsupported`, naming
  the tables only to a caller who may read them) when BigQuery reports a
  passthrough table behind it. When BigQuery reports the table reading only
  itself (a base table), the answer is remembered per process for five
  minutes, and until the set of passthrough tables changes. A view is dry-run
  on every read, so a view redefined in BigQuery to read a passthrough table
  is refused on the next read. A failed dry run refuses
  `passthrough_path_unsupported` and is not remembered. A table name with a
  space is checked like any other; a path containing a backtick, a backslash
  or a line break, or a project or dataset containing whitespace, is refused
  `passthrough_path_unsupported` without a dry run.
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
- **Dataset metadata tables `__TABLES__` and `__TABLES_SUMMARY__`** follow
  the same rule as `INFORMATION_SCHEMA`: a hybrid sub-query or a materialized
  table's SQL that names one, or that BigQuery reports reading one, is refused
  `passthrough_path_unsupported`, because they list passthrough tables' names,
  sizes and row counts.
- **Wildcard tables are refused by BigQuery** over tables with row access
  policies, and over views (a prefix may not match a view). Otherwise a
  wildcard that covers a passthrough table is refused at either check.
  `/api/query` refuses a backtick path to anything unregistered before asking
  BigQuery: a wildcard, a routine (`bq_path_not_registered`).

## Reading a passthrough table

A read of a passthrough table that would run live (`POST /api/query`,
`agnes query`, MCP `query`, a sample through `GET /api/v2/sample/{table_id}`
or `agnes describe`, artifact live data in viewer mode, a data app in viewer
identity) is refused `409 passthrough_reads_unavailable` before any BigQuery
job runs, with a hint to ask an admin to switch the table or its connection
back to `service`. A statement that also reads service BigQuery tables is
refused `mixed_enforcement_unsupported` first (see
[Statements that read both modes](#statements-that-read-both-modes)).

A passthrough table gets no view in the server's analytics database, and the
analytics readers refuse a statement that names one
(`passthrough_path_unsupported`) by its catalog name or by its BigQuery path,
quoted or not and with comments between the parts, so the service identity's
BigQuery attachment, which stays loaded while any service table needs it,
cannot read it. A statement DuckDB cannot serialize (a `PIVOT` inside a
subquery) is read with DuckDB's own tokenizer, and also as BigQuery SQL; when
one of those readings cannot be produced (an unterminated literal in either
dialect, such as `'a\'` in BigQuery) and the statement mentions a passthrough
table's name, dataset or table, it is refused rather than read partially. When every BigQuery table reads as passthrough, the attachment is not
loaded at all.

### Stored results computed under the service identity

While any BigQuery table reads as passthrough, Agnes cannot tell which tables a
stored result was built from, so it serves none that read BigQuery:

| Stored result | While any table reads as passthrough |
|---|---|
| Materialized BigQuery parquet | download, `check-access`, scan, estimate, sample, stored profile, `/api/query` and the MCP per-table lookup (`POST /api/mcp/query-table/{id}`) refuse `passthrough_path_unsupported`; the analytics readers carry the table in the same protected set as a passthrough table, so any other read through them is refused too, and the admin effective-access view does not count its rows. The manifest marks it `server_only`, so `agnes pull` stops downloading it |
| Shared artifact snapshot that read BigQuery | refused `passthrough_path_unsupported` on the reader host, public and password links, REST and MCP; the data listing withholds its row counts, truncation flags and errors |
| Viewer cache entry computed in service mode | not served; the viewer's next refresh recomputes it |

A result that read no BigQuery table is unaffected. All of them are served
again once no BigQuery table reads as passthrough.

### Which paths serve passthrough data

The paths below decide per table: a service table keeps its usual behaviour,
whatever mode its neighbours have.

| Path | For a passthrough table |
|---|---|
| `POST /api/query`, `agnes query`, MCP `query`, artifact live data in viewer mode, data apps in viewer identity | refused `409 passthrough_reads_unavailable` |
| `GET /api/v2/sample/{table_id}` (`agnes describe`, MCP `describe`) | refused `409 passthrough_reads_unavailable`; never cached |
| `POST /api/v2/scan`, `/api/v2/scan/estimate`, `agnes snapshot create`, `agnes query --remote --auto-snapshot` | refused `local_copy_forbidden`: a snapshot is a copy |
| Artifact live data, shared (owner) mode | refused `passthrough_path_unsupported` when the artifact reads a passthrough table: shared data needs a service account (a later phase) |
| A `materialized` BigQuery table that reads as passthrough (only present if the write check was bypassed) | not materialized; every read refused `passthrough_path_unsupported`, including its stored profile (`agnes explore`), re-profiling and the access-policy builder's sample values |
| `POST /api/mcp/query-table/{id}` | refused `passthrough_path_unsupported` |
| `POST /api/query/hybrid` with `register_bq` | a sub-query that reads a passthrough table, `INFORMATION_SCHEMA` or a dataset metadata table (`__TABLES__`, `__TABLES_SUMMARY__`) is refused `passthrough_path_unsupported`; service sub-queries run, checked as under [Service statements](#service-statements-while-any-table-reads-as-passthrough). If the modes cannot be read, every `register_bq` is refused. The main `sql` is refused `passthrough_path_unsupported` before the analytics database is opened when it names a passthrough table by catalog name or BigQuery path (read as described under [Reading a passthrough table](#reading-a-passthrough-table)), or, while any table reads as passthrough, a BigQuery path (`bq.<dataset>.<table>`) that no `remote` BigQuery table reads in the data project the `bq` catalog is attached to, such as an unregistered view over a passthrough table (a table's `bucket` label, a `materialized` table or a table pinned to another project does not count); through the BigQuery extract's catalog (`bigquery.<name>`, `bigquery.main.<name>`) only a table that may be read now: a service `remote` table, or a `materialized` table whose stored result is not withheld (while any table reads as passthrough, no BigQuery `materialized` table is), each by its catalog name. A registry id (`bigquery.<id>`) and every other `bigquery.` name are refused, and the read guard refuses a passthrough or withheld table's id under `bigquery.` on its own |
| Admin access-policy preview (`/policy/preview`, `/preview-groups`, `/preview-matrix`) | refused; preview runs under the service identity |
| Schema and catalog metadata (`/api/v2/schema`, catalog pages) | still the service identity: metadata, not rows |

`/api/query/hybrid` additionally refuses, in every mode, any statement that
calls `bigquery_query`, `bigquery_scan`, `query` or `query_table`, because a
SQL string built at run time cannot be checked.
`/api/query` and `--from-query` snapshots refuse, in every mode and for
admins too, any call to a BigQuery extension function (`bigquery_query`,
`bigquery_scan`, `bigquery_execute`, `bigquery_jobs` and every other
`bigquery_*` function): it would run under the service identity without the
checks above.

## Refusals

Every refusal has the same shape (HTTP 403 unless noted):

```json
{"reason": "<code>", "connection": "bigquery", "hint": "<next step>", "...": "extra fields"}
```

REST returns it as `detail`; the CLI and MCP tools show the reason and the
hint. Each refusal returned to an API caller writes a `source_access.refused`
audit row.

| Reason | When | Next step |
|---|---|---|
| `enforcement_unresolvable` (503, `Retry-After`) | Agnes cannot work out the table's mode right now (see [When a mode cannot be worked out](#when-a-mode-cannot-be-worked-out)); nothing ran | retry; if it persists, an admin checks the BigQuery connections and the table's mode |
| `passthrough_reads_unavailable` (409) | a live read of a passthrough table; reading as the person is not enabled on this instance | ask an admin to switch the table or its connection back to `service` |
| `mixed_enforcement_unsupported` (400) | passthrough and service BigQuery tables in one statement; `passthrough_tables` and `service_tables` name them | split the query, or ask an admin to give the tables one mode |
| `local_copy_forbidden` | a snapshot, scan or estimate of passthrough data (409 when registering a `materialized` table that would read as passthrough) | use `agnes query` |
| `passthrough_path_unsupported` | a path that would read a passthrough table as the service identity (per-table MCP lookup, hybrid registration, policy preview, shared artifact data, a `materialized` BigQuery table, a stored result, a DuckLake file catalog, a statement the analytics reader would serve), or a service statement BigQuery reports reading one (`tables` names it) or cannot list the tables of | the hint names the supported path |

Admin writes that change a mode answer `409` with the same shape:
`passthrough_blocked_by_materialized` (`tables`),
`passthrough_blocked_by_ducklake_file_catalog`,
`enforcement_mode_would_widen` (`tables`; resend with `confirm_widen`), and
`enforcement_change_in_progress` (another such write is being saved; retry).
A mode-changing write while the registry, the connections or the
`data_source.bigquery` settings cannot be read answers
`503 enforcement_unresolvable` and writes nothing; one broken row does not
block other writes.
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

- **No reads as the person yet.** A passthrough table is refused on every
  path until delegated reads are enabled.
- **No shared or materialized copies.** Snapshots, scans and `materialized`
  BigQuery tables are unavailable for passthrough tables, and stored results
  that read BigQuery are withheld while any table reads as passthrough.
- **No statement that reads passthrough and service BigQuery tables
  together.**
- **A service view over a passthrough table is refused.** BigQuery reports a
  view as its base tables, so a service view cannot serve a table that reads
  as passthrough. A service view over another passthrough *view*'s base
  tables is allowed (authorized-view pattern).
- **One BigQuery project is queried.** A table pinned to a non-default
  BigQuery connection takes that connection's mode but reads the default
  connection's project or its own `bq_fqn`.
- **Non-admins name tables by catalog name** on the service path while any
  table reads as passthrough: backticks, multi-part table names and project
  numbers are refused, and so is a correlated array path written as a table.
- **Some BigQuery syntax is refused on the service path** while any table
  reads as passthrough, because the parser does not know it: `APPENDS`,
  `CHANGES`, `ML.EVALUATE`, `ML.TRANSFORM`, `ML.ENTITY_FEATURES_AT_TIME`,
  `OBJ.FETCH_METADATA`, `EXTERNAL_OBJECT_TRANSFORM`, and a table-valued
  function given a `TABLE x` argument it cannot read.

## Audit

| Action | Written when |
|---|---|
| `source_access.materialize_skipped` | the materialize pass skipped a `materialized` BigQuery table because it reads as passthrough |
| `source_connection.create` / `.update` / `.delete` | a BigQuery connection change; `params.enforcement_mode` holds `{before, after}` when the mode changed, `params.tables_widened` how many tables moved from passthrough to service |
| `instance_config.update` / `instance.configure` | a `/admin/server-config` save or a `/api/admin/configure` call that moved the BigQuery data project and tables from passthrough to service (confirmed with `confirm_widen`) also records `params.tables_widened` |
| `update_table` / `unregister_table` | a table edit or unregistration that moved tables from passthrough to service (confirmed with `confirm_widen`) also records `params.tables_widened` and `params.widened_tables` |
| `source_access.refused` | any refusal above |
