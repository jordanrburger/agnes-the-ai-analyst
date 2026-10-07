# SQL reference gate — the parse tree as the primary access check

Status: design, awaiting review (2026-10-07)
Origin: padak's structural suggestion on the source-permissions review (#3150),
after three rounds of "the text scanner reads the statement differently from
the engine" findings (#3454, #3590, #3593).

## Problem

What a non-admin caller may read through `/api/query` and its siblings is
decided today by several independent readers of the same SQL text:

- `_sql_referenced_names` (`app/api/query.py`) parses with DuckDB's
  `json_serialize_sql` and collects view names — but only up to
  `_MAX_ORACLE_SQL_CHARS` (16 KiB); above that it returns `None` and the
  caller falls back to a text search (`_sql_text_references_name`).
- `_sql_qualified_references` parses again, only for artifact live data.
- `_assert_no_ungranted_catalog_ref` finds `catalog.` prefixes by regex.
- `_assert_select_only` holds a blocklist read by a hand-written lexer and
  regexes; `_has_file_table_source` and `_has_sql_string_table_function` read
  the statement with sqlglot.
- `_refused_function_call` and its lists refuse functions by parsed name.
- The hybrid path (`src/remote_query._validate_sql`) has its own, shorter
  subset and lacks the file-source check.

Every one of these is a second implementation of DuckDB's grammar. Each bug
in the last three rounds was the same bug: a reader that saw the statement
differently from the engine that ran it (dollar quoting, backtick names,
U+200B, E-string continuation, `glob (`, `FROM 'file'`). Adding a further
lexer rule closes one instance and leaves the class open.

## Goal

For every statement that DuckDB executes on the local analytics connection
on behalf of a caller, the access decision is made from **DuckDB's own parse
tree** of that exact text:

1. every relation the statement reads is resolved to a concrete
   `(catalog, schema, name)` the caller is allowed to read;
2. every function the statement calls is on an explicit allowlist;
3. a statement DuckDB cannot parse, or parses but cannot serialize, is
   refused — never passed to a text fallback.

The existing text and sqlglot layers stay, but only as extra deny layers
behind the gate.

### Out of scope (this phase)

- Push-down to BigQuery and Databricks. Those statements are additionally
  read under the remote engine's rules (`_assert_googlesql_reading_agrees`,
  #3590) and keep their current guards.
- Removing the extra deny layers. That is a later decision, made from the
  disagreement data this design starts collecting.
- Changing what a caller is granted. The gate enforces the existing grant
  model; it does not redefine it.

## Decisions taken

| Question | Decision |
|---|---|
| Scope | Local DuckDB path: everything through `run_catalog_query` (`/api/query`, `--from-query`, `/api/v2/scan` `from_query`, artifact live data, MCP `query`) plus `/api/query/hybrid`. |
| Statements DuckDB cannot serialize (PIVOT) or that exceed the inspection limit | Refused with a specific error and a rewrite hint. No text fallback. |
| Approach | Parse-tree reference set as the primary check; regex/lexer layers remain only as extra deny. |
| Admins | Go through the same gate. Every existing object is allowed for them; files, unknown functions and unparseable statements are refused for them too. |

## Design

### 1. Module and interface

New module `src/sql_reference_gate.py`, pure (no FastAPI, no repositories):

```python
def resolve_references(sql: str, *, catalog_view: CatalogView) -> References | Refusal
def authorize(refs: References, *, principal: GatePrincipal) -> Refusal | None
```

- `resolve_references` parses `sql` with `json_serialize_sql` on a private
  `:memory:` DuckDB connection (no attachments, no extensions loaded), walks
  the tree once and returns:
  - `relations`: resolved `(catalog, schema, name)` triples, each with the
    text the caller wrote (for error messages);
  - `files`: any relation whose name is a path or a string literal
    (`FROM 'x.parquet'`);
  - `functions`: every function name called, with its kind (scalar,
    aggregate, window, table, macro);
  - CTE names, scoped (nested CTEs, recursive CTEs, CTEs shadowing a real
    table of the same name).
- `authorize` checks the references against the caller's grants and the
  function allowlist (§3) and returns the first refusal, or `None`.
- `CatalogView` describes the analytics connection the statement will run
  on (§2.1). `GatePrincipal` carries `is_admin`, the set of readable views
  and the readable source tables (`kbc`, `sf`, `dbx`, `bq` paths), already
  computed by the existing RBAC code.

Both entry points call the gate **first**, right after the
`query.max_sql_bytes` length cap, and before any existing check.

### 2. Name resolution

#### 2.1 `CatalogView`

Built once per request from the same source as `get_analytics_db_readonly()`
(`src/db.py`), so it lists exactly what that connection attaches:

- **classic layout:** default catalog = the `server.duckdb` catalog, schema
  `main` holding the master views; extract catalogs attached under their
  source directory name; remote catalogs under their `_remote_attach` alias
  (`bq`, `sf`, `kbc`, `dbx`, …), filtered by `src/remote_attach_gate.py`
  exactly as the connection is;
- **DuckLake layout:** default catalog = `lake` (`USE lake`), schema
  `lake.main`.

The view is data, not a live connection: the gate never needs the
analytics database open to decide.

#### 2.2 Rules (mirroring DuckDB's binder)

1. `t` — a CTE in scope, else `<default catalog>.main.t`.
2. `a.b` — schema `a` in the default catalog if it exists there, else
   catalog `a`, schema `main`. Same order as DuckDB's binder.
3. `a.b.c` — catalog, schema, table.
4. Identifiers compare case-insensitively (lower-cased), as DuckDB does.
5. `system`, `temp`, `information_schema`, `pg_catalog` and any
   `duckdb_*` relation are never readable for a non-admin.
6. A name that resolves to nothing known is refused with the same error as
   a name the caller may not read (§4).

A relation is readable when it is a CTE in scope, a master view in the
caller's readable set, or a source-table path the caller is granted (the
same grants `_kbc_guardrail_inputs` / `_sf_guardrail_inputs` read today).

### 3. Function allowlist

- **Table functions:** a short fixed allowlist — `unnest`, `range`,
  `generate_series`. Everything else is refused: `read_*`, `glob`, `query`,
  `query_table`, `pragma_*`, `*_scan`, and every extension's table
  functions.
- **Scalar, aggregate, window functions and macros:** a generated allowlist
  checked into the repo (`src/sql_reference_gate_functions.py` or a data
  file next to it), built from `duckdb_functions()` for the pinned DuckDB
  version, minus a denylist of functions that reach files, network,
  settings or the system — for example `getenv`, `current_setting`,
  `json_execute_serialized_sql`, and Agnes's own internal UDFs.
- **Pragma and table-macro** functions: refused.
- **New DuckDB versions:** a CI test lists `duckdb_functions()` and fails
  on any function in neither the allowlist nor the denylist, so no new
  function ever passes silently; someone has to classify it.

Function names are matched case-insensitively and with the schema
qualifier stripped (`main.read_csv` is `read_csv`).

### 4. Refusals and error codes

The gate fails closed: an exception anywhere inside it is a refusal.

| Code | Status | When | Hint |
|---|---|---|---|
| `sql_not_parseable` | 400 | DuckDB cannot parse the statement | DuckDB's own message |
| `sql_not_inspectable` | 400 | parsed but not serializable (PIVOT) | rewrite PIVOT with `CASE WHEN` + `GROUP BY` |
| `sql_reference_not_allowed` | 403 | relation, catalog or schema not readable (or unknown) | names the object as the caller wrote it; unknown and not granted give the same answer, so existence cannot be probed |
| `sql_function_not_allowed` | 400 | function not on the allowlist | the function name |
| `sql_file_reference` | 400 | file or path as a relation | register the data as a table |

Where an existing error code already covers the case, it is kept, so CLI
and MCP hints (`cli/query_hints.py`) keep working; the table above names
the new codes only for cases that had none.

#### Inspection limit

`_MAX_ORACLE_SQL_CHARS` (16 KiB) exists because parsing was the expensive
oracle behind a text fast path. The implementation measures
`json_serialize_sql` time and peak memory up to 1 MiB:

- if it stays within the per-request budget, the only limit is the existing
  `query.max_sql_bytes` (1 MiB) and the 16 KiB constant goes away;
- if not, a second limit is introduced as an `instance.yaml` key under
  `query:` (read per request, editable in `/admin/server-config`), and a
  longer statement is refused with `413 sql_too_long_to_inspect`.

In both cases the text fallback above the limit is removed.

### 5. What happens to the existing layers

- **Replaced by the gate:** `_sql_referenced_names`,
  `_sql_referenced_names_unguarded`, `_sql_qualified_references`,
  `_sql_text_references_name` (text fallback), and the separate refused-
  function lists (folded into §3).
- **Kept as extra deny, behind the gate:** `_assert_select_only`'s
  blocklist, `_assert_no_ungranted_catalog_ref`, `_has_file_table_source`,
  `_has_sql_string_table_function`, `_refuse_materialized_bigquery_reference`,
  the internal-table checks (`connectors/internal/access.find_internal_refs`)
  and the BigQuery/Snowflake/Keboola guardrail-input readers.
- **Disagreement log:** when an extra layer refuses a statement the gate
  allowed, a structured warning is logged with the layer's name and a hash
  of the statement (not its text). Each such line is either a gate gap or
  a false positive of the old layer; this is the data the later removal
  decision rests on.
- **Hybrid** (`/api/query/hybrid`): the gate runs on the outer statement;
  this closes its missing file-source check.
- **Access policy bodies** (`src/access_policy_validate.py`): validated with
  the same `resolve_references`, which closes the gap where only
  `table.name` was compared and an unqualified or differently qualified
  name could slip through.
- **Access policy rewrite:** the gate runs on the caller's statement before
  `rewrite_sql`; the rewritten statement is not re-gated (its additions are
  admin-authored and validated at save time).

### 6. Testing

1. **The gate alone refuses every known bypass.** All existing bypass
   payloads (`HIDDEN_REFERENCE_PAYLOADS`, file table functions, `FROM
   'file'`, `$$` strings, backtick names, U+200B, E-string continuation,
   `glob (`, `bigquery_*`) run through the endpoints with the extra deny
   layers patched out; each must still be refused. This is what proves the
   gate is primary rather than relying on the layers behind it.
2. **Resolution agrees with DuckDB.** On a test connection with the same
   catalog layout as `CatalogView` (both classic and DuckLake), generated
   references in every shape (1-, 2-, 3-part, quoted, mixed case, CTE
   shadowing, nested and recursive CTEs, schema-vs-catalog ambiguity) are
   resolved by the gate and bound by DuckDB (`EXPLAIN`); the triples must
   match. A DuckDB upgrade that changes binding order fails this test.
3. **Function inventory.** The CI test from §3.
4. **Performance.** A timing bound for a 1 MiB statement through the gate,
   written as a ratio against a small statement (no absolute floor that
   disables the check), plus the existing linear-time guards.
5. **Regression.** Existing guard test files stay green without changed
   expectations, except where a test pins a status code or error code this
   design deliberately changes; each such change is listed in the PR.
6. **Admin path.** Admin statements reading any attached object pass;
   admin statements with files, refused functions or PIVOT are refused.

## Rollout

One feature PR, no switch: the gate is a stricter reading of rules that
already exist, and the disagreement log runs from day one. Statements that
were previously allowed and are now refused fall into three known groups —
PIVOT, statements over the inspection limit, and functions outside the
allowlist — and the changelog fragment names all three. Before the PR goes
ready, the gate is replayed over real statements from one dev instance to
count how many each group would refuse. The query audit keeps only a
200-character `sql_preview`, so the replay runs over the previews that are
complete statements and reports the rest as not replayable, rather than
treating truncated text as a sample.

## Open questions for the implementation plan

- Exact per-request budget for the inspection limit (from the measurement
  in §4).
- Where the generated function allowlist lives (Python module vs. data
  file) and the script that regenerates it.
- Whether the disagreement log also gets a counter in `/admin` telemetry or
  stays log-only for this phase.
