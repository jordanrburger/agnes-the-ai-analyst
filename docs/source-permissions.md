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
to that person. A chat session becomes private to its starter before its
first read as them (see [Private sessions](#private-sessions)); agent memory
and what an agent publishes can still carry rows on to other people; see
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

Three things have no table to decide from, so they turn on as soon as any
BigQuery connection or table is `passthrough`, including a passthrough
connection with no tables yet: the BigQuery data scope in the Google sign-in
consent, the BigQuery card on [My connections](/settings/connections), and the
user guide's page on connecting a BigQuery account.

## Turning passthrough on

Prerequisites:

1. **Postgres app-state.** Personal source credentials and the chat-session
   origin live in Postgres only. On the DuckDB app-state backend the
   `/api/source-credentials` routes answer the typed `501
   requires_postgres_backend`. The stored Google grants are encrypted with
   `AGNES_VAULT_KEY`; without it (outside local development mode, where an
   ephemeral key loses the grants at restart) the connect step stops before Google's
   consent with `vault_key_not_configured`, which `/settings/connections`
   shows for a connect started by hand; the offer right after sign-in silently
   returns the person to their page. The Terraform
   module sets the key; a self-provisioned host sets it as in
   [`DEPLOYMENT.md`](DEPLOYMENT.md).
2. **A Google OAuth client is configured** (`GOOGLE_CLIENT_ID` /
   `GOOGLE_CLIENT_SECRET`), even when nobody signs in to Agnes with Google.
   Passthrough reuses that client for the connect step; there is no second
   client and no new secret. On the client, add the redirect URI
   `https://<your-host>/api/source-credentials/callback` (built from the
   instance's public URL, which must be set) and, on a Google
   Workspace domain, mark the app **Trusted** and, where Google Cloud
   session control requires reauthentication, exempt trusted apps from it,
   so reauthentication does not end the refresh tokens. An instance whose people sign in through Entra or another single
   sign-on can keep Google off the login page with an explicit provider
   list that leaves `google` out (`auth.providers`, or
   `AGNES_AUTH_PROVIDERS`, which wins when set); an unset or empty list
   offers Google sign-in as soon as the client is configured. The connect step does
   not depend on the list. Details:
   [`DEPLOYMENT.md` → BigQuery passthrough](DEPLOYMENT.md#bigquery-passthrough-per-user-google-credentials).
3. **Every person who will query a passthrough table has a Google identity
   with the same email address as their Agnes account.** The connect step accepts only a Google
   account whose verified email matches the Agnes account's email (an ASCII
   part before the `@` is compared without case, any other exactly), and
   refuses any other with `identity_mismatch`. **Connect** on the
   instance's `/settings/connections` shows that refusal; the connect
   offered right after sign-in records it in the audit log and continues to
   the page the person was going to, still unconnected (within the ten
   minutes the connect request stays valid). This holds however
   the person signs in to Agnes: signing in through Entra or Microsoft 365
   does not replace the Google identity, because BigQuery checks permissions
   against Google identities. With an **Internal** consent screen the
   identity must be a Google Workspace or Cloud Identity user in the
   organization that owns the OAuth client's Cloud project; an **External**
   client also accepts other Google accounts, such as one created for the
   work address. A company on Microsoft 365 usually uses Cloud Identity
   federated with Entra, so its people pass Google's sign-in through
   Microsoft, usually reusing their Microsoft session. BigQuery access itself is the IAM in
   the next item, granted wherever the data and billing projects are.
4. **Every person who will query has, in Google Cloud:** `roles/bigquery.jobUser`
   and `roles/serviceusage.serviceUsageConsumer` on the billing project Agnes
   uses (`data_source.bigquery.billing_project`, or `project` when unset), which
   is also their quota project, and read access to the data itself. If either
   role is missing, every query is refused `protected_in_source` naming the
   billing project and the missing role. Results download through the BigQuery REST API,
   never the Storage Read API, which refuses a `cloud-platform.read-only`
   token; `roles/bigquery.readSessionUser` is therefore not needed.
5. **No `materialized` table would become passthrough.** A materialized table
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
6. **The analytics backend is not DuckLake with a DuckDB-file catalog.** That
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
hint says to use the catalog name; when a path the statement writes is the
physical location of a registered table the caller may read, `catalog_names`
maps that path to the table's catalog name and the hint lists the pairs, up
to ten, so the statement can be rewritten in one step; the location is
matched exactly, a two-part path in the project the job runs in, and a table
the caller may not read is never named, with one exception: when the table is
not in the caller's stack but sits in a Data Package they can add,
`addable_packages` maps the path to `{catalog_name, packages}` for up to three
paths and the hint gives one line per table with the
`agnes stack add data_package <id>` command, the same thing a query by the
catalog name already tells them; the hint opens with the readable pairs, then
these lines, before the general guidance, and both stay within one length
budget because an MCP caller sees only the first 600 characters of an error)
when, outside string literals and comments
(read by BigQuery's own lexical rules), it contains:

- a backtick-quoted name that could be part of a path: anything between
  backticks that is not a plain identifier (a letter or underscore, then
  letters, digits or underscores; so a dot, a dash, a space, a backslash, a
  leading digit or nothing at all), or a quoted name directly followed by a
  `.` (a quoted project, dataset, table or alias used as a qualifier, as in
  `` `ds`.t `` or `` `t`.col ``); an unterminated backtick is refused too. A
  plain quoted identifier that is not followed by a `.` stays allowed: a
  column or alias quoted to escape a reserved word (`` r.`orders` ``,
  `` AS `group` ``) and a one-part table name (`` FROM `orders` ``), which is
  read as the same single-part name as the unquoted one. Naming a project or
  dataset takes a dot: inside the backticks or after them it is refused by
  this rule, and before them it makes a multi-part table reference, refused
  by the next one;
- a table reference of two or more parts (`dataset.table`,
  `project.dataset.table`, `bq.dataset.table`, a quoted or dashed variant)
  that is not a catalog name. A table reference is what follows `FROM`
  anywhere except inside a function call's parentheses (and except
  `IS [NOT] DISTINCT FROM`), `JOIN`, a comma in a `FROM` list, a pipe
  `|> JOIN`, and `TABLE`/`MODEL` arguments, in any subquery, CTE or
  parenthesised join; that includes a `FROM` that follows a `WITH` clause and
  a set operation such as `UNION DISTINCT FROM …`;
- a project number in such a reference.

**A path Agnes can turn into a catalog name is rewritten, not refused.** Before
any other check reads a non-admin's statement, Agnes looks at every table
reference of two or more parts. When each one is a three-part
`project.dataset.table` path and the exact physical location of exactly one
registered table the caller may read (project, dataset and table matched
exactly), Agnes replaces each path with that table's catalog name, and the
statement goes on as if the caller had written the catalog names. A two-part
`dataset.table` is never rewritten, because the same text can name a local
relation such as `main.orders`. A reference without an alias keeps the table's
own name as its alias (`FROM proj.ops.orders_src` becomes
`FROM orders AS orders_src`), so `orders_src.amount` and a whole-row
`SELECT orders_src` still resolve. No alias is added when the table's name is
a BigQuery reserved word, which could not be referenced unquoted anyway. A
path is not rewritten when the alias it would need is reserved only in DuckDB,
or is the catalog name of another registered table, which query routing would
read as that table.
The rewrite is all or nothing: a path to an unregistered table, to a table the
caller may not read, to a location two registered tables share, a wildcard or
a decorated name leaves the whole statement as written, and so does a
backtick-quoted name the rule above would still refuse afterwards. So does a
path that could mean something else in the statement: one whose first part
the statement also uses as a name elsewhere (an alias or a CTE, where
`ops.items` may be a field of `ops`), and one whose catalog name the statement
also uses on its own (as a CTE, an alias, a column or a second reference to
the table). A path given as a `TABLE` or `MODEL` argument, a path written with
a space or a comment inside it, and a statement that does not start with
`SELECT` or `WITH` are left as written too. That
statement is then refused as described here. The audit row of a statement
that ran this way records `rewritten_paths`, the number of paths replaced.
An admin's statement is never rewritten, the `where` of a scan or estimate is
not rewritten, and nothing is rewritten on an instance with no passthrough
table.

Column references (`alias.column`), function calls (`ML.PREDICT(...)`,
`SAFE.f(...)`, `UNNEST(alias.field)`) and `EXTRACT(... FROM alias.column)` are
not table references and stay allowed. A correlated array path written as a
table (`FROM t, t.items`) is refused; write it `UNNEST(t.items)`. This covers
the `/api/query` push-down and its policied form, `agnes snapshot create
--from-query` and the scan's `from_query`, and the `where` of a scan or
estimate. Admins (an admin session whose credential reads all tables, never an
agent principal) keep physical paths; for them, hybrid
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
   passthrough table at all. Each object the statement names that the list
   does not hold by name is dry-run on its own and its tables are checked the
   same way. A view over a table that requires a partition filter is checked
   with that column filtered to not null; a name BigQuery cannot read as a
   table on its own (a field of a table alias, a `MODEL` argument) is
   skipped. The statement stops when its own dry run or one of those reports
   no tables, which happens for a view over a view in a linked dataset until
   the view reads its source tables directly or the share exposes the table
   rather than a view.

| Finding | Answer |
|---|---|
| no passthrough object named, no passthrough base table read | runs as the service identity, including over tables nobody registered |
| a passthrough object, and no registered service object | `403 passthrough_path_unsupported` with `tables`: query it by its registered name, on its own |
| passthrough and service objects | `400 mixed_enforcement_unsupported` |
| text Agnes cannot parse | `403 passthrough_path_unsupported`; nothing is sent to BigQuery |
| a statement larger than 256 KiB | `403 passthrough_path_unsupported` ("too large to verify"); nothing is sent to BigQuery |
| no table list from the dry run of the statement or of a view it names (for example a view over a view in a linked dataset) | `403 passthrough_path_unsupported`; when a view's own dry run gave it, `tables` names the view if it is registered and the caller can see it |
| an incomplete table list from the dry run of the statement or of a view it names (50 or more tables, or an entry Agnes cannot read), or a statement type other than `SELECT` | `403 passthrough_path_unsupported`, `tables` as above |
| the dry run fails | `passthrough_path_unsupported`, never a server error: `400` with `bigquery_error` holding BigQuery's message when BigQuery rejected the statement itself, `403` otherwise; nothing runs |

Every `passthrough_path_unsupported` refusal carries `variant`, a short code
for the rule that fired: `catalog_names`, `pipe_syntax`, `unparsed`,
`passthrough_reference`, `unverified_tables`, `unreported_tables`,
`information_schema`, `statement_too_large`, `dry_run_failed`,
`service_account_forbidden`, `unregistered_path`, `materialized_copy`,
`shared_identity` or `not_pushed_down` on `/api/query`, and one code per
other path that refuses (`query_table`, `policy_preview`,
`hybrid_register_bq`, `stored_result`, `stored_result_final`,
`passthrough_read`, `ducklake_file_catalog`, `duckdb_session`,
`not_person_access`). The query audit row records the same `variant`. It
records `credential: delegated` only for a statement that was bound for the
per-person read, not for one refused on the service path.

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
  passthrough table behind it. The answer is never remembered: every read
  is dry-run, whether the object is a base table or a view, so an object
  replaced or redefined in BigQuery to read a passthrough table is refused on
  the next read. A failed dry run refuses `passthrough_path_unsupported`. A table name with a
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

## Connecting your own Google account

Each person connects once. Signing in to Agnes with Google connects
automatically: while any BigQuery connection or table is passthrough, the
Google sign-in consent also asks for the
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
BigQuery one, so nothing is stored (audited `connect_refused`,
`scope_not_granted`). While the modes cannot be worked out
(`enforcement_unresolvable`), sign-in asks for the sign-in scopes only. If the
scope was not granted, no refresh
token came back and none is stored yet, or the Google identity does not match
(audited `connect_refused`, `identity_mismatch`), sign-in still succeeds and
the person stays unconnected. A failure to store the credential never fails
the sign-in. If Google refuses the sign-in request itself because of the
BigQuery scope (`access_denied`, `admin_policy_enforced`, `consent_required`
or `invalid_scope` on the callback, for example when Workspace blocks the
scope for an untrusted client), Agnes retries the sign-in once with only
`openid email profile`, so the person still signs in and can connect later.
A second refusal fails the sign-in as before; the retry never loops. Sign-in
revokes nothing.

A browser sign-in through any other provider (single sign-on, including the
Okta preset, Microsoft, Keboola, an email link or a password) continues
straight into the connect flow below when some BigQuery table reads as
passthrough (an unresolvable mode does not count) and the person has no
active BigQuery credential: the sign-in redirects to
`/api/source-credentials/bigquery/connect?next=<target>`, and the callback
returns to the original target. Where the Google Workspace domain signs in
through the same identity provider (for example Google federated to Okta over
SAML), a person already signed in there reaches Google's consent screen
without a password. Declining consent, or any failure of the step, lands on
the original target without a credential; sign-in itself never fails because
of it. The step is offered once per browser session within ten minutes, so it
never loops.

Anyone reconnecting, or who skipped that step, uses the explicit connect flow:

- **Web:** [My connections](/settings/connections) → the BigQuery card →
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
person's Agnes email: the domain exactly (letter case aside; a non-ASCII
domain compared in its IDNA form, and only when it is already in canonical
form), and the part before `@` ignoring letter case only when it is plain
ASCII, so a lookalike such as the Kelvin sign `K` never matches `k`; otherwise nothing is stored and the
page shows `identity_mismatch`. The granted scopes must include the BigQuery
scope (Google lets a person untick it on the consent screen); otherwise nothing
is stored, `source_access.connect_refused` is audited with
`scope_not_granted`, and the page asks the person to connect again and tick
the BigQuery box. Sign-in applies the same check. The tokens are stored encrypted with the
instance vault key, are never returned by any API, and are never logged.
Disconnecting deletes them and revokes the grant at Google (best effort).
Reconnecting replaces the stored tokens and revokes nothing: Google's revoke
ends the person's whole grant to the client, which would kill the tokens just
stored.

The connect flow starts only while some BigQuery connection or table reads
as passthrough; otherwise it parks nothing and lands on My connections with
`passthrough_not_enabled` (`enforcement_unresolvable` while the modes cannot
be worked out). A person can start it six times a minute, counted through the
coordination backend, so the limit holds across replicas that share it
(per process with the in-memory backend).

Start the connect flow on the instance's canonical host. A browser that
arrived through a `DOMAIN_ALIAS` name holds its session cookie on the old host,
and the callback on the canonical host does not see it.

## How a passthrough read runs

- For every request Agnes resolves the **person** behind it (see
  [Who counts as a person](#who-counts-as-a-person)), fetches that person's
  own access token and builds a fresh BigQuery client for that one request.
  A token is handed out only with at least the read deadline
  (`data_source.bigquery.query_timeout_ms`, 600 s when it is `0`) plus 60
  seconds of life left, capped at 30 minutes; otherwise it is refreshed first.
  A credential stored without a refresh token cannot be refreshed, so once its
  token has less life left than that it is refused `credential_expired` and
  the person reconnects, rather than starting a query the token cannot finish.
  A token that still lapses while the query runs is renewed in place: the
  client refreshes it through Agnes's single-flight refresh and keeps polling
  the same job. A renewed token always has at least 5 minutes of life left,
  because the Google client refuses one with less than 3 minutes 45 seconds;
  when no such token can be had the read answers `source_unavailable`. A
  renewal for a read that started before the person reconnected answers
  `source_unavailable` ("connection was replaced") and never uses the new
  connection's token. One refresh runs at a time per person and connection, across
  replicas when coordination is shared: the refreshing process holds a lease
  of the token-endpoint timeout plus 10 seconds and renews it while Google
  answers, so a crashed holder blocks the others for at most about 40
  seconds. Other requests wait for its result with backoff for up to 15
  seconds, or the read deadline when that is shorter, and then answer
  `source_unavailable`. Nothing person-scoped is
  cached in a process-wide client, the BigQuery DuckDB session pool, the
  analytics connection or the DuckLake reader.
- The statement runs through BigQuery `jobs.query`. The consent scope is
  read-only, which `jobs.insert` refuses, so passthrough has no dry run and no
  byte estimate before execution (`POST /api/query` with `dry_run` makes no
  BigQuery call for such a statement and reports `estimated_bytes: null`).
  Instead BigQuery enforces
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
- Only Google decides that a credential is dead. When Google refuses a
  refresh as revoked (`invalid_grant`), Agnes marks the stored credential
  expired, writes `source_access.token_refresh_failed` and answers
  `credential_expired`. The mark is a compare-and-set on the credential
  generation the read used, so a credential the person reconnected in the
  meantime survives: every connect, sign-in capture and reconnect takes a new
  generation from a database sequence, so a generation never repeats, not
  even after a Disconnect deletes the row. The mark starts a 60-second
  cooldown for that generation, kept in memory by each server process
  (another process or replica does not see it), during which that process
  refuses it `credential_expired` even if the mark could not be written. An
  expired credential is refused without calling Google or BigQuery until the
  person reconnects.
- A 401 from BigQuery never expires the credential. The client first renews
  the token and retries; a 401 that survives the renewal moves the stored
  token's expiry to now (compare-and-set on the generation and on the token
  BigQuery rejected, so a newer token another replica stored is kept), writes
  `source_access.credential_rejected` and answers `source_unavailable`, so the
  next request refreshes the token, and a revoked grant then shows up as
  `invalid_grant`. A transient
  refresh failure (Google unreachable) writes `token_refresh_failed` without
  marking anything; the person gets `source_unavailable` or, while the old
  token is still valid, their answer.
- A statement that mixes a passthrough table with another source (a local
  table, another engine) is refused `cross_source_passthrough_unsupported`:
  the join would need the service identity's ATTACH. One that mixes it with a
  service BigQuery table is refused `mixed_enforcement_unsupported` (above).
- A passthrough table gets no view in the server's analytics database, and
  the analytics readers refuse a statement that names one
  (`passthrough_path_unsupported`) by its catalog name or by its BigQuery
  path, quoted or not and with comments between the parts, so the service
  identity's BigQuery attachment, which stays loaded while any service table
  needs it, cannot read it. A statement DuckDB cannot serialize (a `PIVOT`
  inside a subquery) is read with DuckDB's own tokenizer, and also as
  BigQuery SQL; when one of those readings cannot be produced (an
  unterminated literal in either dialect, such as `'a\'` in BigQuery) and the
  statement mentions a passthrough table's name, dataset or table, it is
  refused rather than read partially. When every BigQuery table reads as
  passthrough, the attachment is not loaded at all.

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
A shared snapshot whose last run failed and that kept no earlier rows records
the tables that run's dry run listed, so its error (a BigQuery timeout, say)
is checked like a result: readers and the data listing get the error when
none of those tables reads as passthrough, and it is withheld otherwise or
when the run failed before its dry run. One that still carries rows from an
earlier success next to a new error keeps the record of those rows.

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
| Materialized parquet | download, `check-access`, scan, estimate, sample, stored profile, `/api/query` and the MCP per-table lookup (`POST /api/mcp/query-table/{id}`) refuse `passthrough_path_unsupported`; the analytics readers (legacy and DuckLake) carry the table in the same protected set as a passthrough table, so any other read through them, hybrid queries included, is refused too, and the admin effective-access view does not count its rows. Built from a passthrough table, the manifest marks it `server_only` and `source_passthrough` and `agnes pull` deletes the local copy; one Agnes has no record for is marked `stored_withheld` but not `server_only`, and `agnes pull` only stops downloading it. When the record cannot be read (a database error), the table is treated as having no record: withheld, never marked `source_passthrough`, and that run of the mirror uploads no BigQuery parquet and deletes nothing. The object-store distribution mirror does not upload a withheld parquet and deletes the object it uploaded earlier, so no signed URL serves it; while the modes cannot be read it mirrors no BigQuery parquet and deletes nothing. Before it publishes a new parquet the materialize pass records the tables the new result reads together with those the current record names, and after the publish it narrows the record to the new ones; if the first write fails the parquet is not published. A run that is refused or fails keeps the previous parquet and record, so a table built only from service tables and already recorded stays served while it runs and after a failure, and a crash between the two writes withholds more, never less. A table with no record yet (its first run after this release) gets none from the first write, so it stays withheld until the second write, or the next good run if that write fails |
| Shared artifact snapshot | refused `passthrough_path_unsupported` on the reader host, public and password links, REST and MCP; the data listing withholds its counts. The next refresh rebuilds it, or is refused if the statement still reads passthrough data. A failed run that kept no earlier rows is checked by the tables its dry run listed, and its error is shown when none reads as passthrough |
| Viewer cache entry (service mode) | not served; the viewer's next refresh recomputes it |

The record is Postgres-only (`artifact_data_snapshots.source_bases` and the
`materialized_result_bases` table, migration `0189_stored_result_bases`, joined
to the rest of the chain by the empty merge revision
`0205_merge_stored_result_bases`).

### Which paths serve passthrough data

The paths below decide per table: a service table keeps its usual behaviour,
whatever mode its neighbours have.

| Path | For a passthrough table |
|---|---|
| `POST /api/query`, `agnes query`, MCP `query` | runs as the person |
| Artifact live data, viewer mode | runs as the viewer |
| Data apps in viewer identity | run as the viewer inside Agnes; the app receives the rows, never the credential (refused inside a refused session and under view-as, below) |
| `GET /api/v2/sample/{table_id}` (`agnes describe`, MCP `describe`) | runs as the person; a billed `jobs.query` with the same cap, never cached |
| `POST /api/v2/scan`, `/api/v2/scan/estimate`, `agnes snapshot create`, `agnes query --remote --auto-snapshot` | refused `local_copy_forbidden`: a snapshot is a copy |
| Artifact live data, shared (owner) mode | refused `passthrough_path_unsupported` when the artifact reads a passthrough table: shared data needs a service account (a later phase); use viewer mode. A snapshot stored before the change is refused too, on the reader host, public and password links, REST and MCP, and the reader host's data listing (`GET /p/{share_id}/data`) withholds its row counts, truncation flags and errors |
| Artifact viewer-mode cache | an entry cached while the artifact's tables read as `service` is not served once one of them reads as passthrough; the viewer's next refresh recomputes it as the viewer |
| A `materialized` BigQuery table that reads as passthrough (only present if the write check was bypassed) | not materialized; every read refused `passthrough_path_unsupported`, including its stored profile (`agnes explore`), re-profiling and the access-policy builder's sample values; a shared artifact over it is refused like one over a remote table |
| Data apps in owner identity, agent PATs | refused `principal_unresolvable`: a service credential, not a person |
| `POST /api/mcp/query-table/{id}` | refused `passthrough_path_unsupported`; use `/api/query` or MCP `query` |
| `POST /api/query/hybrid` with `register_bq` | a sub-query that reads a passthrough table, `INFORMATION_SCHEMA` or a dataset metadata table (`__TABLES__`, `__TABLES_SUMMARY__`) is refused `passthrough_path_unsupported`; service sub-queries run, checked as under [Service statements](#service-statements-while-any-table-reads-as-passthrough). If the modes cannot be read, every `register_bq` is refused. The main `sql` is refused `passthrough_path_unsupported` before the analytics database is opened when it names a passthrough table by catalog name or BigQuery path (read as described under [How a passthrough read runs](#how-a-passthrough-read-runs)), or, while any table reads as passthrough, a BigQuery path (`bq.<dataset>.<table>`) that no `remote` BigQuery table reads in the data project the `bq` catalog is attached to, such as an unregistered view over a passthrough table (a table's `bucket` label, a `materialized` table or a table pinned to another project does not count); through the BigQuery extract's catalog (`bigquery.<name>`, `bigquery.main.<name>`) only a table that may be read now: a service `remote` table, or a `materialized` table whose stored result is not withheld (see [Stored results computed under the service identity](#stored-results-computed-under-the-service-identity)), each by its catalog name. A registry id (`bigquery.<id>`) and every other `bigquery.` name are refused, and the read guard refuses a passthrough or withheld table's id under `bigquery.` on its own |
| Admin access-policy preview (`/policy/preview`, `/preview-groups`, `/preview-matrix`) | refused; preview runs under the service identity. Run `agnes query` (or ask in chat) as that user |
| `agnes pull` (and `agnes update`) | removes local copies of BigQuery data; see below |
| Schema and catalog metadata (`/api/v2/schema`, catalog pages) | still the service identity in Phase 1: metadata, not rows |

`/api/query/hybrid` additionally refuses, in every mode, any statement that
calls `bigquery_query`, `bigquery_scan`, `query` or `query_table`, because a
SQL string built at run time cannot be checked.
`/api/query` and `--from-query` snapshots refuse, in every mode and for
admins too, any call to a BigQuery extension function (`bigquery_query`,
`bigquery_scan`, `bigquery_execute`, `bigquery_jobs` and every other
`bigquery_*` function): it would run under the service identity without the
checks above.

### Local copies on analysts' machines

The manifest marks every table the caller may read whose local copy would
hold passthrough data: a passthrough table, and a `materialized` one built
from a passthrough table, by its lineage record or, when it has none, because
its query names one (`source_passthrough: true` on its entry, and a
top-level `source_passthrough: {"bigquery": [ids and names]}`, absent when
there are none). A `materialized` table that is withheld only because Agnes
has no record of which tables it was built from, and whose query names no
passthrough table, is marked separately
(`stored_withheld: true` on its entry, top-level `withheld_stored: [ids and
names]`): `agnes pull` does not download it and does not delete the copy it
already has. On its next run `agnes pull` (also run by `agnes update` at
session start) deletes:

- local parquets of the tables marked `source_passthrough`;
- snapshots of those tables;

and moves snapshots it cannot attribute to a table in the manifest (such as
one made with `agnes snapshot create --from-query`, which may hold BigQuery
rows) into `user/snapshots/.passthrough-quarantine/<UTC timestamp>/`. Nothing
there is deleted; move a snapshot back into `user/snapshots/` if it came
from another source. The move runs on the first pull that sees a passthrough
table, on the first pull that sees one after a pull that saw none (service
mode was back, so BigQuery snapshots could be made again), and on a pull
whose set of passthrough tables is larger than the previous pull's. Each move
takes only unattributed snapshots fetched since the previous move
(`bigquery_passthrough_swept_at` in the sync state, with
`bigquery_passthrough_seen` and `bigquery_passthrough_keys`), so a snapshot
moved back by hand is not moved again. While the passthrough set stays the
same, BigQuery snapshots are refused, so a new unattributed one comes from
another source and stays. A switch to service mode and back with no pull in
between leaves no trace the workspace can see; the next pull deletes the
snapshots of passthrough tables it can attribute, but not an unattributed one
made in that window.

`agnes pull` changes nothing locally unless the server decided: when the
server cannot read the modes, or cannot build any of the manifest's
`data_packages`, `direct_tables`, `memory_domains` or `knowledge_artifacts`
sections, `GET /api/sync/manifest` answers `503` (`enforcement_unresolvable`
or `manifest_unavailable`, with `Retry-After`), and `agnes pull` exits
non-zero, deletes and moves nothing (parquets, snapshots, knowledge corpora
and digests alike), and says to retry.

A CLI older than this release does not know `stored_withheld`. Because such
a table is not marked `server_only`, the older CLI does not delete its local
copy; when that copy is out of date it tries to download the new one, the
download is refused, and the pull exits non-zero until `agnes update` brings
the CLI up to date.

Each move of unattributed snapshots goes into a folder of its own,
`user/snapshots/.passthrough-quarantine/<UTC timestamp>-<random suffix>/`,
holding each snapshot's `.parquet` and `.meta.json`; a later move never
writes into an earlier folder. Nothing reads from it: `agnes snapshot list`
does not show those snapshots and queries cannot reach them, though
`agnes disk-info` counts their size. To keep one, move both of its files back
into `user/snapshots/`; the next `agnes pull` registers it again. To discard
them, delete the folder.

It prints one line naming what it removed and, separately, the snapshots it
moved and where. The same names appear in `agnes pull --json`
(`passthrough_removed`, with the moved ones also in
`passthrough_unattributed`, and `passthrough_quarantine` naming the
directory), the `agnes update` run report and the stdio MCP `pull` result.
Copies made outside the workspace (an export, a CSV, a file an agent wrote)
are not found; neither is anything on a machine that never runs the CLI
again.

## Who counts as a person

A passthrough read needs exactly one person. These are refused
`principal_unresolvable`:

- service accounts and system identities;
- agent PATs and hosted data-app (`data-app:<slug>`) tokens;
- users authenticated by the Keboola `X-StorageApi-Token` header;
- an admin using view-as, on the main host and on the artifact reader host
  alike: the view-as actor travels with the request (the main host's
  identity, the reader host's data token) to the check, cached viewer rows of
  a passthrough artifact are not served under view-as, and no data-app
  viewer token is minted while any BigQuery table reads as passthrough;

A plain user PAT and a browser session are the person. An agent run by
someone other than its owner reads with the **running** person's credential;
a scheduled run reads as the schedule's owner.

### Chat sessions

Every chat session records the credential that started it. Reads inside a
session whose origin is refused answer `principal_unresolvable` with a
`session_origin` field and a hint:

| Origin | Passthrough reads |
|---|---|
| web chat (`session`), user PAT (`user_pat`), schedule (`schedule`), a Slack direct message (`slack_dm`), a run preparing an answer for another person's agent (`agent_exchange`) | allowed, as the person |
| started by an agent PAT (`agent_pat`) | refused |
| a Slack channel thread answered by a channel-bound agent (`slack_routed`): everyone in the channel reads it | refused; ask in a direct message |
| a Slack channel thread (`slack_thread`), even one a person started: everyone in the channel reads it | refused; ask in a direct message |
| driven by anyone other than the person who started it (`foreign_driver`) | refused from then on, including the starter's own later turns |
| shared by its starter with someone else (`shared`, set by an invite) | refused from then on |
| started by an agent webhook trigger (`webhook`) or an artifact watch (`artifact_watch`) | refused; nobody is asking in person. Ask the question yourself in a new conversation |
| service credential (`service`) | refused |
| a Brain Score attempt run as another person (`brain_score`) | refused, even when the person who started the run is the one it runs as |
| sessions with no recorded origin | mapped by surface: web chat reads as `session`, a Slack direct message as `slack_dm`; agent-API and other API sessions, Teams and Slack threads are refused |
| any other value (`unknown`), including an origin a background job carried that is not in this table | refused |

The origin only moves toward refused: an agent PAT that posts a turn,
approval or answer into a person's session marks it `agent_pat`, and it stays
so. A delegated child session inherits its parent's origin.
The allowed origins are a fixed list; anything not on it is refused, so a
new surface or a new way of starting a session reads nothing as a person
until it is added.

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

### Private sessions

A read under a person's delegated credential is allowed outside any chat
session for a caller who is that person (`/api/query`, `agnes query`, MCP
`query` outside chat, `/api/v2/sample`), and inside a chat session only when
the session is **private**: no other person can join it, drive it or receive
its results (an administrator still reads its transcript in the admin session
viewer, audited; see the table below). One `UPDATE … RETURNING` marks the session private
(`chat_sessions.private_since`) once the credential's token is in hand and
before any BigQuery job starts, so before any result exists, and the mark is
never removed. A read refused before that point (no credential, an expired
one) leaves the session as it was, so it can still be shared. The read is allowed
only when, in that same statement:

1. the person reading is the session's starter;
2. the session's origin reads as a person (the allowed list above);
3. it has no agent, or the agent's owner is the starter (a grantee's session
   on someone else's agent is readable by that owner and its agent PAT, so it
   is never private);
4. it is not a Slack channel thread;
5. it is not a delegated child (`@delegate`), or the session it was delegated
   from is itself private to the same starter. A child's read claims an
   eligible parent in the same transaction, so the answer it hands back lands
   in a session only the starter can read; a child under a parent that can
   never be private (someone else's shared agent, a shared
   conversation) cannot read as the person at all. A child whose parent is
   not recorded (created before this rule) is refused.

Otherwise the read is refused `403 session_not_private`. The claim is checked
again when BigQuery returns, before the rows are released. When two first
reads race, exactly one marks the session and writes the
`source_access.session_private` audit row.

A conversation one agent opens in another agent (a child session, recorded
in `delegated_from`) follows the same rule in both directions:

- A private session may open a child only in the starter's own agent. Opening
  one in someone else's agent is refused before the child is created, so no
  message written from the private transcript reaches a session that agent's
  owner or its PAT can read.
- The child of a private session is created private, in the same insert,
  before any message is written to it.
- A child's answer is handed back only while the relation still holds: a
  child that is private returns its answer only to a parent private to the
  same starter.

| Entry point | Private session | Answer |
|---|---|---|
| `GET /api/v1/sessions/{id}`, `/artifacts`, `/artifacts/{aid}`, and every drive route (`/messages`, approvals, questions, cancel, delete) | caller is not the starter (an agent PAT counts as its agent's owner), or an admin viewing as the starter | `404 session_not_found`, as for any session the caller cannot see |
| `GET /api/chat/sessions/{id}/messages` and every session file route under `/api/chat/sessions/{id}/files` | an admin viewing as the starter | `404` |
| Agent run close (web chat, `/responses`, background jobs) | | the run's `summary` and its `outcome` (the validated `response_format` answer) are not stored; status, tokens and cost are |
| Conversation corpus (`GET /api/admin/conversations/corpus`, the push sink, session facets) | | the session is left out |
| Admin session viewer (`GET /api/admin/sessions/{user}/{file}/transcript`, `/download`, `/api/admin/sessions/search`, `/api/admin/users/{id}/sessions/…`) | an admin | readable, as any other chat transcript; each read is audited (`session.transcript_view`, `session_download`, `admin.sessions_search`, `session_bulk_download`) |

The mark is one conditional update that leaves a private session alone: a
drive that races the first read either marks the session first (and
the read is refused `session_not_private`) or finds it private and is refused
`403 session_private` (the WebSocket closes `4403 session_private`) before its
turn is delivered.

### Personal Knowledge Repository reads

A read of a person's own Personal Knowledge Repository inside a chat session
(`knowledge_repository_search`, `knowledge_repository_read`,
`knowledge_repository_links`, and their REST routes under
`/api/me/knowledge-repository/`) claims the session private with the same
statement and the same six conditions, with two differences that keep the
repository's boundary from moving when the passthrough rules move:

- Condition 2 uses the repository's own fixed origin list,
  `REPOSITORY_ORIGINS = {session, user_pat, schedule, slack_dm}` in
  `src/source_access/session_audience.py`, not the passthrough list above. An
  origin added to the passthrough list later does not reach the repository
  unless this list changes too. A Slack direct message (legacy `slack` rows on
  a DM included) reads **non-private notes only**: its answer is posted in
  Slack, which private notes never reach, so search, read and links there
  leave out every note whose effective visibility is private, at the reader
  (`RepositoryReader.normal_notes_only`). Only `session`, `user_pat` and
  `schedule` read private notes; a session whose origin cannot be read reads
  normal notes only.
- Condition 7: an agent-to-agent origin (`AGENT_TO_AGENT_ORIGINS`, today
  `cos_thread`, `cos_helper` and `agent_exchange`, and any later origin whose
  output another person reads) never reads the repository, and neither does a
  session delegated from one, even when it has one starter and no other
  participant. `agent_exchange` is the origin of a run that answers another
  person's agent; a session it consults inherits it. It reads passthrough
  sources like `schedule`, and such a read makes the session private, so its
  answer reaches the other person only after the owner approves it.

A read of notes another person shares with the reader
(`shared_with_me`, `shared_knowledge_search`, `shared_knowledge_read`, and
their REST routes under `/api/v1/me/shared-knowledge`) uses the same statement
with a narrower list: `session`, `user_pat` and `schedule`. A Slack direct
message never reads them, because a shared note is treated as the reader's
private note and its answer would be posted in Slack. The audit row is
`source_access.session_private` with `reason: knowledge_repository_shared`, and
the session records the owners and paths it read in
`chat_sessions.shared_reads`.

The same claim sets `chat_sessions.knowledge_repository_touched_at` on the
session (and on the private parent it was delegated from). The audit row is
`source_access.session_private` with `reason: knowledge_repository`. A refused
read answers `403 session_not_private` with `connection: knowledge_repository`
and marks nothing. A marked session:

- exports no prompt or completion content over OTLP (broker completion spans,
  server-side generation spans and the engine's OTLP relay), whatever
  `observability.content_export` says; metadata still flows;
- is withheld from every admin transcript surface: `GET
  /api/admin/sessions/{username}/{session_file}/transcript` and `/download`,
  `GET /api/admin/users/{user_id}/sessions/{session_file}/download` and
  `/download-all` (left out of the zip), the live tail (`POST
  /admin/chat/{id}/tail-ticket`, WebSocket `/admin/chat/{id}/tail`), the
  admin basis of `GET /api/v1/agents/{slug}/runs/{run_id}/transcript`, and the
  run prompt, summary and outcome in the run list and detail for anyone but
  the person who started it. Those answer `403 transcript_withheld` (the tail
  closes `4403`); the admin session search matches it by name only. Its chat
  transcript file is no longer written to the analyst session store, and an
  earlier copy is removed on the next export.

Only repository-marked sessions are withheld; a session made private by a
BigQuery passthrough read keeps today's admin behaviour.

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
| `credential_expired` | Google refused to refresh the grant (revoked, or killed by session control) | reconnect (`connect_url`), then retry |
| `principal_unresolvable` | no single person behind the request (service credential, agent PAT, refused chat session, view-as) | make the request as a signed-in person, or start a new conversation of your own |
| `session_not_private` | a delegated read inside a chat session that cannot be private to the reader: shared, someone else's agent, a Slack channel thread, a delegated child whose parent cannot be private to the same person, or a reader who is not the starter (see [Private sessions](#private-sessions)) | start your own conversation and ask there |
| `session_private` | sharing, joining or forking a conversation that already read data as its starter, or delegating from it to someone else's agent (a `denied` delegation result, not an HTTP error) | only the starter can use it; start a new conversation to share or to ask that agent |
| `identity_mismatch` | at connect: the Google account is not the Agnes account (shown on [My connections](/settings/connections) as `connect_error=identity_mismatch`, not as a JSON body) | connect the Google account that matches your sign-in |
| `cross_source_passthrough_unsupported` (400) | a passthrough table mixed with another source in one statement | query the BigQuery tables on their own |
| `enforcement_unresolvable` (503, `Retry-After`) | Agnes cannot work out the table's mode right now (see [When a mode cannot be worked out](#when-a-mode-cannot-be-worked-out)); nothing ran | retry; if it persists, an admin checks the BigQuery connections and the table's mode |
| `mixed_enforcement_unsupported` (400) | passthrough and service BigQuery tables in one statement; `passthrough_tables` and `service_tables` name them | split the query, or ask an admin to give the tables one mode |
| `local_copy_forbidden` | a snapshot, scan or estimate of passthrough data (409 when registering a `materialized` table that would read as passthrough) | use `agnes query`; results are not stored on your machine |
| `passthrough_path_unsupported` | a path that would read a passthrough table as the service identity (per-table MCP lookup, hybrid registration, policy preview, shared artifact data, a `materialized` BigQuery table, a DuckLake file catalog, a statement the analytics reader would serve), or a service statement BigQuery reports reading one (`tables` names it) or cannot list the tables of | the hint names the supported path |
| `protected_in_source` | BigQuery denied the read; `object` names the table, `columns` the policy-tagged columns, `required_role` a missing project role | drop the named columns (`SELECT * EXCEPT (…)`), or ask the data owner for access |
| `source_unavailable` (502) | BigQuery or Google's token endpoint could not be reached, or another request's refresh of the same credential did not finish in time, or BigQuery still rejected the token after renewing it (the next request refreshes it); or Google refused the read because the connection's scope does not cover it (`ACCESS_TOKEN_SCOPE_INSUFFICIENT`, hint says so) | retry later; for a scope refusal ask the administrator (connect and sign-in store a credential only when the BigQuery scope was granted) |

`connect_url` is absolute when the instance's public URL is set (`PUBLIC_URL`,
else `server.public_url` in `instance.yaml`, else a pinned `AGNES_BASE_URL` /
`SERVER_URL` origin — the same value the Google callback's `redirect_uri` is
built from) and root-relative (`/api/source-credentials/bigquery/connect`)
otherwise; it never falls back to a localhost address. A root-relative link
means the instance has no public URL, and until an administrator sets one the
connect flow itself answers `public_url_unset`. `agnes query` prefixes such a
link with the server it is talking to; the catalog page's table preview links
only an absolute `connect_url`.

`protected_in_source` is what lets an agent recover from a `SELECT *` over a
policy-tagged column: the body names the column, and the retry with
`EXCEPT (…)` returns the rows the person may see.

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

- **No shared or materialized copies.** Snapshots, scans and `materialized`
  BigQuery tables are unavailable. Large analyses run in BigQuery, bounded by
  the per-query cap.
- **What a person was shown persists per person.** Passthrough reads are
  not copied anywhere shared, but these person-scoped stores keep them:
  - **Chat history.** The rows a person was shown stay in the tool results
    of their chat messages on the server. Later BigQuery revocations do not
    remove them.
  - **Server-side session corpora.** Session analysis and other features
    that read chat history read these rows as well, except that a private
    session is left out of the conversation corpus export and the session
    facet walk.
  - **The per-viewer artifact cache.** Viewer-mode live data is cached per
    viewer for two refresh intervals of the artifact. Until the entry
    expires it can still be served to that viewer, even after BigQuery
    revoked them.
  - **Uploaded Claude Code transcripts.** `agnes push` uploads them, and
    they can hold a person's passthrough results. This is an accepted limit
    of this phase.
- **Delegated reads only in private sessions.** A shared conversation,
  someone else's shared agent, a Slack channel thread and a delegated child
  of any of these cannot read as a person at all (`session_not_private`); a
  session that did read as its starter stays private to them for good, and
  can delegate only to the starter's own agents. An admin viewing as the
  starter cannot open it either. See [Private sessions](#private-sessions).
- **Two features can still carry one person's rows to other people.** Neither
  is refused in this phase; tracking where a row came from (provenance) is a
  later phase:
  - **Agent memory notebooks.** In a private session on the starter's own
    agent, with `memory_write_mode` `auto` or `propose`, the run can write a
    note holding those rows, and active notes are put into every later run of
    the agent, for every other caller the owner shares it with.
  - **Published artifacts and static content.** An agent can build an
    artifact from the person's rows in their private session and publish it
    to groups or a public link.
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
- **Viewer-identity data apps** read passthrough tables with the viewer's own
  login, through Agnes: the delegated credential never reaches the container,
  but the app's code receives exactly the rows the viewer may read and
  decides where they go. That is inherent to viewer mode; publish only apps
  you trust.
- **Daily byte quota** under-counts queries over row-level-security tables,
  because BigQuery does not report their bytes.
- **Non-admins name tables by catalog name** on the service path while any
  table reads as passthrough: backtick-quoted paths (a quoted name holding
  a dot, dash or space, or followed by a dot), multi-part table names and
  project numbers are refused, and so is a correlated array path written as
  a table. A plain quoted identifier, such as a column `` r.`orders` ``,
  stays allowed.
- **Some BigQuery syntax is refused on the service path** while any table
  reads as passthrough, because the parser does not know it: `APPENDS`,
  `CHANGES`, `ML.EVALUATE`, `ML.TRANSFORM`, `ML.ENTITY_FEATURES_AT_TIME`,
  `OBJ.FETCH_METADATA`, `EXTERNAL_OBJECT_TRANSFORM`, and a table-valued
  function given a `TABLE x` argument it cannot read.
- **Results stored before passthrough was turned on are withheld** until the
  next materialize or refresh records what they were built from. A
  materialized table's first run after this release keeps it withheld until
  the run's record is written after the publish.
- **A statement can straddle a publish.** The read-time gate checks a
  materialized table's record before the statement reads its parquet, and
  the two are not one atomic step, so a statement checked just before a
  materialize run publishes can read the new parquet by milliseconds. The new
  SQL is itself refused if it reads a passthrough table, so this matters only
  when a base table changes mode during that run.

## Audit

| Action | Written when |
|---|---|
| `source_access.connect` / `source_access.connect_refused` | a person connected, or a connect callback or Google sign-in was refused for a security reason; `params.source` on `connect` is `connect` or `google_sign_in` |
| `source_access.disconnect` | a person disconnected |
| `source_access.session_private` | a chat session became private to its starter before its first delegated read (`resource` names the session) |
| `source_access.token_refresh_failed` | a refresh failed: a revoked grant (the credential is marked expired) or a transient failure (nothing is marked) |
| `source_access.credential_rejected` | BigQuery rejected the person's token during a read even after renewing it; `params.invalidated` says whether the stored token's expiry was moved to now so the next request refreshes it (false when a reconnect won the race, another replica had already stored a newer token, or the write failed). The credential is never marked expired by this |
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
