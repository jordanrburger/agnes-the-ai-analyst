# Company data and access

**In Agnes:** Library, data packages

One catalog of your organization's data, where each person sees the tables their groups were granted.

> **Status:** Available

**Requires:** data packages granted to your groups by an admin.

## Why it matters {#why}

Getting a number often starts with a search for the right table and the
right permission. AI assistants add a risk: one connected with a broad
warehouse account can read far more than the person asking it.

In Agnes, an administrator connects the data sources once, groups tables
into **data packages** (such as "Sales" or "Finance") and grants each
package to groups of people. Every way you reach data, from web chat to a
scheduled agent, then follows the same catalog and rules.

**A concrete scenario.** A regional sales lead asks: "How did repeat orders
develop by country over the last 30 days?" Agnes finds the orders table in
the Sales package she was granted. The table is large and lives in the
warehouse, so Agnes sends one filtered question there and answers. A
colleague without the Sales package does not see that table in the catalog
and cannot query it himself. If she shares one of her agents with him, he
can ask through that agent, which works with her access; a row-level policy
on the table still applies to him, so he sees only his own rows.

## What you can do {#can-do}

**Browse everything in one place** · Available — The **Library** lists the
data packages, files and other resources you can use. Each row says whether
your agents can already use it. A table you cannot find is usually not
granted to you; ask your admin.

**Start from data packages, not table names** · Available — A package page
lists its tables with descriptions, example questions and known pitfalls.

**Check a table before you ask** · Available — A table page shows columns,
a small sample of real rows, the admin's notes and when it last updated.
**Ask Agnes** opens a chat that starts from that table.

**Use data from many systems** · Available — An admin connects Keboola,
Google BigQuery, Jira, Databricks, Snowflake or tools on other MCP servers.
Uploaded spreadsheets and CSV files become tables too.

**Search SharePoint documents** · Admin turns on — Documents from SharePoint
are crawled together with their permissions. What you can do with them is
described in [Company knowledge](p04-company-knowledge).

**Copied tables and live tables** · Available — Most tables are *copied
periodically*: Agnes fetches them on a schedule, answers are fast, and the
data is as fresh as the last copy. Very large tables are *queried live*:
they stay in the warehouse, every question goes there, the answer is
current, and the warehouse does the work (and may charge for it).

**Safety limits on live questions** · Available — Limits differ by
warehouse. For BigQuery, Agnes estimates how much data a question will read
and stops it before it runs if the estimate is over the limit. Databricks
cannot estimate in advance, so Agnes caps how much data may come back and
refuses an answer that hit the cap rather than returning part of it.

**Keep a filtered copy for your own analysis** · Available — Copy only the
rows and columns you need from a large live table to your computer, after
checking the size.
**Requires:** the Agnes command-line tool.

**See BigQuery as your own Google account sees it** · Admin turns on — For
tables an admin switches to this mode, Agnes asks BigQuery with your own
Google account, so you get the rows and columns BigQuery allows you. You
connect your account once on **My connections**.
**Requires:** Postgres app-state; Google sign-in set up by your operator;
BigQuery permissions for each person in Google Cloud.

**Row and column protection inside a table** · Admin turns on — An admin
attaches an access policy so that, for example, each cost centre sees only
its own invoices and personal columns are masked. Agnes tells you when you
are looking at a filtered slice.

## How it looks {#looks}

```screenshot
path: /library
state: Knowledge tab, filter set to data packages, at least four packages with a mix of "Agents can query this" and "Add to my agents"
crop: list area only, without the rail
caption: The Library shows only what you were granted and says for each row whether your agents can already use it.
```

```screenshot
path: /catalog/p/{slug}
state: a data package with four or more tables, descriptions and example questions filled in
crop: package header and table list
caption: A data package page explains what the data can answer before you ask anything.
```

```screenshot
path: /catalog/t/{id}
state: a live (remote) BigQuery or Databricks table; Columns, Preview data, Good to know and Query mode visible
crop: full table page without the rail
caption: The table page lists the columns, shows at a glance whether the table is copied or queried live, and names the data package it belongs to.
```

**Walkthrough.** In the **Library**, search for what the data is about
("invoices"), open the matching package and then the table. For a live
table, give a time range and columns ("last 30 days, by country"), then
click **Ask Agnes**.

## Who controls it {#controls}

- **Your own access.** You see what your groups are granted. Most access
  goes people → groups → grants; administrators manage groups and grants on
  `/admin/access`.
- **Administrators** connect sources, decide which tables are copied or
  live, build data packages and attach access policies (previewed as a
  given person before saving).
- **You** decide which granted packages your agents use (**Add to my
  agents**) and, for optional packages, whether the command line keeps a
  local copy (**Keep a local copy**).
- **Server-only tables.** An admin can mark a table server-only: you can
  query it, but the table file is never handed out to laptops. If such a
  table also has an access policy, the command line may download your own
  filtered slice of it, up to a size limit (10 GiB by default).
- **Agents.** An agent works within its owner's access and may be narrowed
  further by its scope; an admin may also grant an item to an agent
  directly. When the owner shares the agent, colleagues use it with the
  agent's authority, while row-level access policies apply to the person
  actually asking, so each person sees their own rows. See
  [Agents that work for you](p05-agents).
- **Limits.** BigQuery: 5 GiB scanned per question; Databricks: 1 GiB
  returned per answer. Both are defaults an admin can change.

---

*Below: for builders*

## How it works {#how}

```diagram
title: From source to Agnes
kind: layers
nodes: Keboola and uploaded files; Jira; BigQuery, Databricks, Snowflake; MCP server tools; Connector (extract.duckdb); Sync orchestrator; Analytics DuckDB
edges: Keboola and uploaded files -> Connector (extract.duckdb): batch pull, local; Jira -> Connector (extract.duckdb): webhooks update local tables; BigQuery, Databricks, Snowflake -> Connector (extract.duckdb): materialize or remote; MCP server tools -> Connector (extract.duckdb): materialize; Connector (extract.duckdb) -> Sync orchestrator: _meta + views; Sync orchestrator -> Analytics DuckDB: ATTACH
caption: Every source produces the same extract contract, which the orchestrator attaches into one analytics database. BigQuery can serve remote views; Databricks and Snowflake can be materialized or queried remotely.
```

```diagram
title: From Agnes to your answer
kind: layers
nodes: Analytics DuckDB; Query API (grants, access policies, engine cost guards); Web chat and agents; MCP connector; CLI and laptop
edges: Analytics DuckDB -> Query API (grants, access policies, engine cost guards): views; Query API (grants, access policies, engine cost guards) -> Web chat and agents: rows; Query API (grants, access policies, engine cost guards) -> MCP connector: rows; Analytics DuckDB -> CLI and laptop: agnes pull, granted tables
caption: Every server-side read goes through one query path that applies grants, policies and the engine's cost guard; agnes pull downloads only granted, distributable tables.
```

Every connector writes the same output: an `extract.duckdb` file with a
`_meta` table (name, description, rows, size, extraction time, query mode)
plus parquet files for copied data. The sync orchestrator attaches each
extract into one analytics database and creates a view per table. Remote
tables are views that point at the warehouse through a DuckDB extension, so
no data is downloaded.

Each registered table has one of three query modes:

| `query_mode` | Meaning | Typical sources |
|---|---|---|
| `local` | Copied from the source on a schedule into parquet. Jira webhooks update these tables as issues change. | Keboola, Jira, uploaded files |
| `materialized` | Agnes runs a registered SQL query on a schedule and keeps the result as parquet; it then behaves like `local`. | BigQuery, Keboola, Databricks, Snowflake, MCP server tools |
| `remote` | The data stays in the warehouse; each statement runs there. | BigQuery, Databricks, Snowflake |

Independently of the mode, a row can be `server_only`: queryable on the
server, never distributed by `agnes pull` as a table file. For a
`server_only` table with an access policy, `agnes pull` fetches the caller's
policy-filtered slice through the same scan path `agnes snapshot create`
uses, gated by `access_policies.max_bytes_per_auto_snapshot` (default
10 GiB, `0` disables it).

Server-side reads go through `POST /api/query`. It accepts SELECT statements
only, checks every referenced table against the caller's grants, substitutes
an access policy where one is attached, and hands a remote statement to its
engine. One statement may touch one remote engine; a join across BigQuery and
Databricks is refused (`remote_cross_engine_unsupported`) and the fix is to
snapshot each side first. Cost guards differ by engine: a BigQuery statement
is dry-run to price the scan and refused above
`data_source.bigquery.bq_max_scan_bytes` (default 5 GiB); Databricks has no
dry run, so `data_source.databricks.max_bytes_per_remote_query` (default
1 GiB) caps the returned bytes and a capped result is refused, never
returned short.

With BigQuery passthrough, the read runs under the person's own Google
credential. Agnes keeps no shared copy of that data (no snapshot,
materialized table or shared cache) and never falls back to the service
account.

### Example: ask a live table one bounded question

**Requires:** a personal access token (`$PAT`, created on `/me/profile`) and a granted
`query_mode='remote'` BigQuery table, here `web_sessions`.

```bash
curl -X POST https://<your-agnes>/api/query \
  -H "Authorization: Bearer $PAT" -H "Content-Type: application/json" \
  -d '{"sql": "SELECT country_code, COUNT(*) AS sessions FROM web_sessions WHERE event_date >= DATE '\''2026-09-01'\'' GROUP BY 1", "limit": 100}'
```

**Expected result:** `200` with `columns`, `rows`, `row_count`,
`truncated`, and `bytes_scanned` (the dry-run estimate, with
`bytes_scanned_basis: "dry_run"`). If the table carries an access policy,
`row_scope` names the policied tables so the caller knows the rows are a
slice.

**Typical error:** the scan estimate is above the cap.

```json
{"detail": {"reason": "remote_scan_too_large", "scan_bytes": 9876543210,
  "limit_bytes": 5368709120, "tables": ["..."], "suggestion": "..."}}
```

Narrow the `WHERE`, or take a filtered snapshot instead:

```bash
agnes snapshot create web_sessions --select event_date,country_code,session_id \
    --where "event_date >= DATE_SUB(CURRENT_DATE(), INTERVAL 30 DAY)" --estimate
agnes snapshot create web_sessions --select event_date,country_code,session_id \
    --where "event_date >= DATE_SUB(CURRENT_DATE(), INTERVAL 30 DAY)" --as recent_sessions
agnes query "SELECT country_code, COUNT(*) FROM recent_sessions GROUP BY 1"
```

## Build on it {#build}

CLI (any signed-in user):

```bash
agnes catalog                               # tables you can query, with query mode
agnes schema <table>                        # columns and types
agnes describe <table> -n 5                 # a few real rows
agnes query "SELECT country, COUNT(*) FROM orders GROUP BY 1"
agnes query --remote "SELECT COUNT(*) FROM <remote_table>"
agnes stack browse                          # packages granted to you
agnes stack add data_package <id>           # keep a local copy of an optional package
agnes pull                                  # download or refresh local copies
agnes sources connect bigquery              # connect your Google account
```

REST (Personal Access Token as `Authorization: Bearer`):

```bash
curl https://<your-agnes>/api/catalog/tables -H "Authorization: Bearer $PAT"
curl https://<your-agnes>/api/me/effective-access -H "Authorization: Bearer $PAT"
```

MCP tools (through the connector URL `/api/mcp/http`): `catalog`, `schema`,
`describe`, `query`, and `effective_access` (why a table returns fewer rows
than expected).

Admin CLI:

```bash
agnes admin register-table ...                         # register a table
agnes admin data-package create --name "Sales" --slug sales
agnes admin data-package add-table sales <table_id>
agnes admin connection mode <connection_id> passthrough
agnes admin update-table invoices --server-only
agnes admin update-table invoices --policy @policy.sql --policy-note "Why this policy exists"
agnes admin table-policy preview invoices --as person@example.com
```

## Extend it {#extend}

- **New data source**: write `connectors/<name>/extractor.py` that produces
  `extract.duckdb` with a `_meta` table and, for copied data, parquet files.
  The orchestrator picks it up automatically; remote sources add a
  `_remote_attach` table naming the DuckDB extension to load.
- **Any MCP server as a source**: an admin registers an upstream MCP server
  and sets a tool to materialize, which turns its output into a refreshed
  table that is queried like any other.
- **Access policies as code**: one SQL SELECT per table, with the caller's
  `$user_email`, `$user_id` and `$user_groups` as variables, previewed per
  person before saving. Policies attach only to `remote` or `server_only`
  tables.
- **Your own client**: anything that calls `POST /api/query` or the MCP
  tools gets the same grants and policies as the web chat.

## What's next {#next}

Not available yet; designed only:

- **Reading "as each person" beyond BigQuery.** Passthrough covers BigQuery
  today. The source-native permissions design describes the same model for
  Snowflake, Databricks Unity Catalog and SharePoint.

## Learn more {#more}

- User guide: [Finding and adding data](/documentation/finding-data)
- User guide: [Connecting your Google account for BigQuery](/documentation/connect-bigquery-account)
- User guide: [The Agnes CLI and Claude Code](/documentation/cli-and-claude-code)
- Related pages: [Metrics and business definitions](p03-trusted-numbers),
  [Company knowledge](p04-company-knowledge),
  [Agents that work for you](p05-agents),
  [Connect your own tools](p09-your-tools),
  [Governance, privacy and cost](p10-governance),
  [Technical deep dive](t-technical-deep-dive)

<!-- sources: app/user_docs/finding-data.md, app/user_docs/connect-bigquery-account.md, docs/DATA_SOURCES.md (Query Modes, server_only auto-snapshot), docs/table-access-policies.md (scope, auto-snapshot, snapshots), docs/source-permissions.md (prerequisites), docs/superpowers/specs/2026-09-30-source-native-permissions-design.md, app/switches.py (access_policies, access_policy_auto_snapshot_max_bytes default 10 GiB, sharepoint default off, stack_auto_membership), cli/lib/pull.py (~1222 auto-snapshot gating, ~2991 _auto_snapshot_policied_table), connectors/databricks/remote.py (byte_limit, truncated result refused), app/api/query.py (QueryRequest/QueryResponse ~733-770, bq_max_scan_bytes default 5368709120 ~717, databricks max_bytes_per_remote_query default 1073741824 ~3284, remote_scan_too_large ~5594), src/remote_engines.py (remote_cross_engine_unsupported), connectors/jira/extract_init.py (query_mode local), cli/commands/{snapshot,query,stack,sources,admin,admin_data_package,admin_connection}.py, cli/lib/snapshot.py, app/api/mcp/foundation_tools.py, REVISION-1.md §3 -->
