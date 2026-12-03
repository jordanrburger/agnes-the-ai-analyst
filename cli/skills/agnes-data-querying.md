---
name: agnes-data-querying
description: Use when querying any data in Agnes — discovery first, estimate before fetch, materialize scoped subsets locally
---

# Querying Agnes data

When asked about ANY data in Agnes, follow this protocol: **discover → choose tool → fetch (with estimate) → query locally → clean up**.

## Discovery first

Before writing ANY query, understand what's available:

```bash
agnes catalog --json | jq <filter>     # know what's available
agnes schema <table>                    # learn columns + types
agnes describe <table> -n 5             # see real values for shape
```

**Never** write `SELECT * FROM <table>` blindly. For local-mode tables it's wasteful; for remote-mode tables it can blow up at 225M+ rows.

## Choose the right tool

`agnes query` defaults to `--scope auto`: it runs locally when the table is
synced and falls back to server-side execution when there is no local data or
the table never leaves the server. A `[scope]` note on stderr says where it
ran. `--remote` and `--local` are shorthands for `--scope server` and
`--scope local`. Auto fallback runs the query server-side as written, so for a
large remote table still prefer a filtered snapshot or an explicit aggregate.

When a table an access policy restricts for you is touched, the query response
lists it under `row_scope.restricted_tables` (a 403 with `restricted_by: source`
means the data source refused your own permission). Start the answer with that
it is restricted for the person. Never state any count or figure from the
result, not even qualified ("returned zero rows"), and never answer "no data". In
a web chat, the structured `query` tool and `agnes query` in Bash show a card by itself for a restricted
table whose `request_access_packages` is not empty (with Request access, or,
when requests are not set up, stating the table is restricted with the package
page link; the note says which): say in one sentence that it is shown, do not
call `package_access_offer` and do not repeat its link. When requests are not
set up, never say they can request access or offer it as a next step: tell them
to ask the people who manage the data. Without that card give the package page link from
`request_access_packages`; when it is an empty list, say the table is not shared
with them through any data package they can see and they should ask the people
who manage the data; when the entry has no `request_access_packages` (or the
`[restricted]` line has no `packages`), say only that it is restricted for them,
with no claim about packages. For a source refusal (403), look at what it prints: when it
gives a package page link, call `package_access_offer` in a web chat, and
anywhere else give that link; when it gives no package page link, do not call
the tool: say the table is restricted for them and they should ask the people
who manage the data, without claiming anything about which data packages they
can see. The `[restricted]` line `agnes query` prints on stderr feeds that card;
do not repeat it.

For a question about the data quality of a package or table, use its stored
quality report first. `agnes catalog --json` (MCP `catalog`) shows only the mark, `quality`, on a table
of a package with a report (the table's mark, the package score, grade and `measured_at`); for the
summary and top recommendations call `describe` on a table of that package: `describe` (or `agnes schema --json`: the plain output
leaves `quality` out) carries `quality` for a
table in a package with a report (the table's mark, the package score, grade,
summary, `measured_at`, the first 3 `recommendations` and the counts
`recommendation_count` and `finding_count`), and `full_report` links the package page with the
whole report. Profile the data yourself only when there is no report, and never
profile a table that is restricted for the person.

Tables in `agnes catalog` have a `query_mode`:

| Mode | Means | How to query |
|------|-------|--------------|
| `local` | parquet synced on laptop | `agnes query "SELECT …"` directly |
| `remote` (e.g. BigQuery) | parquet NOT on laptop | `agnes snapshot create` subset → snapshot, OR `agnes query --remote` one-shot |

A separate `server_only` flag (independent of `query_mode`) marks a table that
is materialized on the server but never synced to the laptop. Plain
`agnes query` still answers it by falling back server-side; only `--local`
fails with "table does not exist". The catalog shows it in `server_only` and
`fetch_via`.

For **remote tables**, you MUST either:
1. `agnes snapshot create` a filtered subset → query the local snapshot (preferred), OR
2. `agnes query --remote` for one-shot server-side execution. It works on every
   `remote` row, tables and views alike: a statement over BigQuery tables only
   runs as one BigQuery job with filters and columns pushed down (BigQuery does
   not push a `LIMIT` into a view's body, so filter views explicitly). A scan
   cap (default 5 GiB, set in `/admin/server-config`) refuses expensive
   statements with `remote_scan_too_large`. A Live Keboola table is read in full
   first, so one with more than 800,000 rows is refused with
   `remote_scan_too_many_rows` whatever the filter; a table-id snapshot of a Live Keboola
   table is refused too, so ask an admin to register it as materialized with a
   date window, or peek with a plain `LIMIT` of at most 100,000.

### Exact document counts

For an exact count or list of files by title, distinct file contents, or
occurrences of a word in those files, resolve the collection and call
`collections_document_counts`. Discover the tool by name if needed. Use
`match="prefix"` for a series and `match="exact"` for a complete title, or
omit `name` to cover every file in the collection.
Pass inclusive date bounds for dates in filenames and `word` for a
case-insensitive whole-word count. Use the returned counts, month groups
and source files for the answer. Report the stated limit on completeness
when the calculation is incomplete.

For how many documents mention a word or phrase, or to list every one, call
`collections_search` with `count_mentions` (CLI `--count-mentions`) set to the
term and each form of it you want counted. It covers every collection you can
read, of any size, and cites the documents; `collections_document_counts` stays
the tool for titles, filename dates, distinct contents and word-occurrence
totals in one collection. Say that the number counts documents that mention the
term, not documents about it. When `mentions.status` is `incomplete` say why;
when it is `unavailable`, count with `collections_document_counts` and state its
limits.

### Exact answers from connected document tables

For an exact answer from records in connected document tables, start with `collections_list`
and set `document_calculations_operation` to `sum` for a total, `list` for a
complete list, or `join` for a relationship. Choose `sum` when asked how much
values add up to, including when each subject is named. Use the requested
operation throughout discovery. If none of the returned
calculations matches, pass `document_calculations_next_after` as
`document_calculations_after` with the same operation until the cursor is null.
When an entry matches, call `collections_prepare_calculation` in the same turn.
Copy its Collection ID, entry key as `calculation_id`, and `revision` as
`calculation_revision` from the listing. The listing gives you these arguments.
When the entry describes a selection, copy the complete subject strings from
the question into `where_values` without shortening, translating or dropping
prefixes. Pass only these arguments.
`collections_prepare_calculation` makes a private card. Omit `private_card`.
Wait for the tool to return `awaiting_reader` before saying the card is ready.
When the selection is unavailable, rediscover the current entry with the same
operation and retry with the current revision and full subject names.
Ask the person to check the names when the card has a selection, then open it.
Access and completeness are checked when it opens.
If there is no matching Approved Calculation, use `collections_exhaustive_query`
with the selected Collections and the named table and columns. Give the business
key and, for a total, the unit. Look up the published schema before constructing
that query. Pass advertised calculation IDs only to `collections_prepare_calculation`.
If the operation lacks verified inputs, tell the person what is
missing from a complete result. If discovery says it is unavailable on the
current surface, ask the person to use a private web conversation.
Original prose requires approved records from a
Reviewed Evidence Manifest.
For named subjects, use `where_field` and one `where_values`
entry per required subject. All requested values need current supporting records.
For a question that omits table or column names, find the Collection with
`collections_list` and read `document_query_schema` in `collection_get`.
Use the published table, key and column names. For a total, use `operation="sum"`
and supply the unit. If more than one Collection is needed, set `collection_id`
to one and put the remaining IDs in `additional_collection_ids`. Clarify any
unknown mapping before computing. In web chat, set `private_card=true` only on
the fallback `collections_exhaustive_query` tool. Ask the person to check any
selected names before opening the result in the card. From an interactive CLI
with the reader's own credentials, use
`agnes collections exhaustive-query`. Present a complete answer only for a
verified result. If verification fails, report that the complete answer is
unavailable. Ranked search results cannot establish the completeness of a
list, total or join.

## The `agnes snapshot create` workflow (preferred for remote tables)

### 1. Estimate first

Always estimate before fetching:

```bash
agnes snapshot create web_sessions_example \
    --select event_date,country_code,session_id \
    --where "event_date >= DATE_SUB(CURRENT_DATE(), INTERVAL 30 DAY) 
             AND country_code = 'CZ'" \
    --estimate
```

Output tells you scan cost, expected rows, and local bytes — so you know if it's reasonable.

### 2. If reasonable, fetch to snapshot

```bash
agnes snapshot create web_sessions_example \
    --select event_date,country_code,session_id \
    --where "event_date >= DATE_SUB(CURRENT_DATE(), INTERVAL 30 DAY) 
             AND country_code = 'CZ'" \
    --as cz_recent
```

### 3. Query the local snapshot

```bash
agnes query "SELECT event_date, COUNT(*) FROM cz_recent GROUP BY 1 ORDER BY 1"
```

## Heuristics for `agnes snapshot create`

| Requirement | Why |
|-------------|-----|
| **Always `--select` specific columns** | Avoid implicit `SELECT *` on remote (expensive) |
| **Always `--where` for remote tables** | Otherwise add `--limit` to keep result bounded |
| **Always `--estimate` first if unsure** | Also when `agnes schema` shows `partition_by`/`clustered_by`, or the fetch could exceed ~1 GB locally. BigQuery estimates are free dry runs. Databricks has no dry run: its estimate runs a real filtered `COUNT(*)` on the warehouse (exact rows, no scan bytes) and counts against your daily estimate allowance — filter first |
| **Reuse snapshots across questions** | `agnes snapshot list` before fetching — existing snapshot? Skip the fetch |

## BigQuery SQL flavor for `--where`

For `source_type=bigquery` (per `agnes catalog`), use BigQuery SQL syntax:

| Syntax | Example |
|--------|---------|
| Date literal | `DATE '2026-01-01'` (NOT `'2026-01-01'::date`) |
| Timestamp literal | `TIMESTAMP '2026-01-01 00:00:00 UTC'` |
| Now | `CURRENT_DATE()`, `CURRENT_TIMESTAMP()` |
| Date arithmetic | `DATE_SUB(CURRENT_DATE(), INTERVAL 30 DAY)` |
| Regex | `REGEXP_CONTAINS(col, r'pattern')` (raw string!) |
| NULL check | `col IS NOT NULL` (standard) |
| Cast | `CAST(x AS INT64)` (NOT `INT`) |

For `source_type=keboola` / `source_type=jira` (local), use **DuckDB SQL** in your `agnes query` calls — there's no `--where` on local since fetch is implicit.

## Snapshot hygiene

- Reuse snapshots across questions in the same conversation
- Use descriptive names: `cz_recent`, `orders_q1_us`, `sessions_today`
- Drop with `agnes snapshot drop <name>` when done with a topic
- Check total cache size with `agnes disk-info`

## When NOT to use `agnes snapshot create`

| Scenario | Use instead |
|----------|------------|
| Single aggregate on remote BASE TABLE (`SELECT COUNT(*)`) | `agnes query --remote "SELECT COUNT(*) FROM web_sessions_example"` — cheap, no fetch needed (the whole statement runs as one BigQuery job) |
| Single aggregate on remote VIEW/MATERIALIZED_VIEW | Same syntax works, but a view's own body can still scan a lot: BigQuery does not push a `LIMIT` into it, so add a `WHERE` on the view's columns. Cost guardrail (default 5 GiB) catches expensive scans → 400 `remote_scan_too_large` with `agnes snapshot create` suggestion. Pivot to `agnes snapshot create <id> --where '<predicate>'` if rejected. |
| Throwaway exploration with raw BQ syntax | `agnes query --remote "SELECT … FROM <registered_id>"` — direct `bq."<dataset>"."<table>"` paths are now registry-gated (403 `bq_path_not_registered` if not registered). Register first or use the catalog id. |
| Multi-table JOIN, every table BigQuery `remote` | Run it as ONE `agnes query --remote` statement — all BigQuery remote tables in the statement are pushed down together as a single BQ job, still subject to the `remote_scan_too_large` scan cap (narrow the `WHERE` or pivot to `agnes snapshot create` if the cap is hit). |
| Multi-table JOIN crossing engines (BigQuery + Databricks) | Refused server-side (400 `remote_cross_engine_unsupported`) — no push-down or ATTACH fallback. `agnes snapshot create` EVERY remote input first (filtered `--select`/`--where` each; snapshot create supports both BigQuery and Databricks `remote` rows), then `agnes query` the JOIN locally over the snapshots. |
| JOIN mixing one `remote` table with a `local` one | `agnes snapshot create` the remote side, then `agnes query` the JOIN locally over the snapshot + the local table. |

## Business meaning: read the definitions once, in batches

Before computing any business metric, read its canonical definition rather
than deriving one from column names:

```bash
agnes catalog --metrics                                    # what is defined
agnes catalog --metrics --show revenue/net --show orders/aov  # several, one call
agnes semantic-model context dataset metric relationship   # the whole layer, compact, one call
agnes semantic-model context metric --id net_revenue --id aov  # full detail, batched
agnes glossary search "<term>"                             # what a business term means here
agnes semantic-model validate-query "<SQL>"                # check BEFORE running
```

Three rules, in cost order:

1. **Batch.** Every one of those flags is repeatable. Twenty single-id
   lookups cost twenty round trips and leave twenty payloads in the
   conversation, which every later turn then carries — for the same answer
   one call would have given.
2. **Don't re-read.** A definition you looked up earlier in the session is
   still valid. Re-fetching it adds cost and nothing else.
3. **Validate, don't hope.** `validate-query` catches a constraint violation
   (an excluded order state, a wrong grain) and a dialect mismatch before
   the query hands you a confidently wrong number.

Never invent metric SQL. A term the layer does not define is something to
say plainly, not something to guess.

A certified query (`agnes certified-query list`, `agnes certified-query show <slug>`)
is used as it is: bind its `$name` parameters and change nothing else in its SQL. To get
its number, run it with `agnes certified-query run <slug> --param name=value` (MCP
`certified_query_run`), which runs it on the server as you and prints whether it is
certified. When `show` lists any `inputs`, that is the only way: never copy its SQL into
`agnes query`, which cannot read the tool calls those inputs make.

## When the table you need isn't in `agnes catalog`

The catalog reads from `system.duckdb::table_registry` — entries land there only via admin registration, not auto-discovery. If `agnes catalog` doesn't show what the user is asking about:

1. Tell the user the table isn't registered
2. Hand off to an admin (or, if you have admin role yourself, follow the **agnes-table-registration** skill). Where Can't-Answer Reports are on, file what is missing with `agnes report cant-answer "<question>" --missing data --what "<short name>"` (the MCP tool `report_cant_answer`) and tell the user you logged it for the admins
3. Don't `agnes query --remote` your way around it — the catalog gap means the registry doesn't track this dataset, RBAC can't gate it, and quotas don't apply

## Protocol summary

1. **Discover**: `agnes catalog`, `agnes schema`, `agnes describe`
2. **Check query_mode**: local (direct) or remote (fetch or --remote)?
3. **For remote**: `--estimate` first, then `agnes snapshot create` with `--select` + `--where`
4. **Snapshot name**: descriptive (`cz_recent`), reuse across questions
5. **Query**: `agnes query` against snapshot; DuckDB SQL syntax
6. **Cleanup**: `agnes snapshot drop` when done; `agnes disk-info` to check size
7. **Business metrics**: canonical definition first, batched in one call, validated before running — never invented
