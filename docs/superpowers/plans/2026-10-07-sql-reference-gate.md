# SQL Reference Gate Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make DuckDB's own parse tree the primary access check for every statement run on the local analytics connection, so that no text scanner can disagree with the engine about what a statement reads or calls.

**Architecture:** A new pure package `src/sql_gate/` parses the caller's SQL once with `json_serialize_sql`, resolves every relation to `(catalog, schema, name)` against a snapshot of the analytics connection's layout, and authorizes relations and functions against the caller's grants and a generated function allowlist. `run_catalog_query`, `run_remote_select_to_arrow` and the hybrid engine call it first; the existing regex/sqlglot layers stay behind it as extra deny and log when they disagree.

**Tech Stack:** Python 3.12/3.13, DuckDB 1.5.x (`json_serialize_sql`, `duckdb_functions()`, `EXPLAIN`), FastAPI, pytest.

**Spec:** `docs/superpowers/specs/2026-10-07-sql-reference-gate-design.md`

## Global Constraints

- No comments in added or changed code lines (docstrings only where the program consumes them: FastAPI/Typer/MCP). The "why" goes in the PR description.
- New configuration is an `instance.yaml` key read with `get_value(...)` on every call, declared in `app/api/admin.py` `_KNOWN_FIELDS`; no environment variable.
- No new DuckDB app-state surface (A3); this plan touches no repository or migration.
- Errors follow the existing shapes: where a case already has a response (status + `detail`), the gate returns exactly that response; new `detail` dicts carry `"error": <code>` and `"message"`.
- The gate fails closed: any exception inside it is a refusal, never a pass.
- Push-down to BigQuery and Databricks is out of scope; their guards are unchanged.
- Local test runs: only the files a task names, `-n 2` at most, never the full suite; CI is the full-suite gate.
- Every `git add` names explicit paths.
- **Precondition:** PR #3625 (`src.db.snapshot_local_views` / `local_view_names`, taken before the remote catalogs attach) is merged into `main` before Task 4 starts. Without it, building the catalog view enumerates the BigQuery project over the network (measured 36–38 s per request).

## Decisions made while planning (rulings on the spec)

- **Inspection limit = 256 KiB, new key `query.max_inspected_sql_bytes`.** Measured on DuckDB 1.5.2: a 1 MiB statement takes 0.3–0.5 s to serialize and produces up to 52 MB of JSON (peak RSS ~0.9 GB for the probe process). 256 KiB is ~0.12 s and ~13 MB. Longer statements get `413 sql_too_long_to_inspect`. (Spec §4 left this to measurement.)
- **System relations are refused for every caller, admin included** (`system`, `temp`, `information_schema`, `pg_catalog`, `duckdb_*`, `sqlite_*`, `SHOW TABLES`/`SHOW ALL TABLES`), reusing `_CATALOG_METADATA_MESSAGE` with status 400 — this matches the blocklist, which already refuses them for admins.
- **Unknown relations are refused for every caller**, because an unknown name is where DuckDB's replacement scans (files) start. A non-admin gets `table_not_in_stack_message(<name as written>)` (same as an ungranted view). An admin gets `sql_reference_not_found`.
- **Access-policy bodies stay on sqlglot** (they can be written in a remote engine's dialect). The gap from spec §5 is closed there by refusing a catalog- or schema-qualified table reference unless it equals the policy table's own qualification (Task 9).
- **Known relations in the default schema** = views in the pre-attach snapshot ∪ `view_name_for_registry_row(r)` for every registry row (protected/passthrough BigQuery rows have no view; the planner rewrites them) ∪ internal table ids.
- **Source-catalog paths** (`bq`, `sf`, `kbc`, `dbx` remote aliases) are authorized by extracting each engine's existing per-path decision into a function both the old regex loop and the gate call (Task 6). Behaviour of the old loops does not change.

## Review Focus

1. A CTE that shadows a granted or ungranted table name, referenced from an *earlier* CTE in the same `WITH` — the gate must treat that inner reference as the real table, never as the CTE.
2. A two-part name `a.b` where `a` is both a schema in the default catalog and an attached catalog — the gate must resolve it the way DuckDB's binder does (schema first).
3. Upper-case or quoted identifiers (`"Orders"`, `MAIN.orders`) for a granted view — must pass; for an ungranted one — must be refused.
4. A statement exactly at and one byte over 256 KiB — at passes through the gate, over gets `413 sql_too_long_to_inspect`, never a text fallback.
5. An admin running `SELECT * FROM <extract_catalog>.main.<table>` and a granted passthrough BigQuery table by name — both must keep working.

Each line has its test in the owning task (Tasks 1, 4, 5, 2, 5 respectively).

---

## File Structure

| File | Responsibility |
|---|---|
| `src/sql_gate/__init__.py` | Public surface: `check_sql`, `GatePrincipal`, `Refusal`, `refusal_to_http` |
| `src/sql_gate/parse.py` | Parse once, walk once: relations (with CTE scoping), functions (with kind), show refs; refusals for unparseable / not inspectable / not SELECT / multi-statement / too long |
| `src/sql_gate/catalog_view.py` | `CatalogView` (layout of the analytics connection) and `resolve()` (DuckDB binder rules) |
| `src/sql_gate/functions.py` | Load the generated allowlist + hand-kept denylist; `function_allowed(name, kind)` |
| `src/sql_gate/functions_allowed.txt` | Generated, one name per line |
| `src/sql_gate/functions_denied.txt` | Hand-kept, one name per line |
| `src/sql_gate/authorization.py` | `authorize(parsed, resolved, principal)` → `Refusal | None` |
| `scripts/dev/generate_sql_gate_functions.py` | Regenerates `functions_allowed.txt` |
| `scripts/dev/sql_gate_replay.py` | Replays audit `sql_preview` rows through the gate (pre-ready measurement) |
| `src/sql_length.py` | Add `max_inspected_sql_bytes()` |
| `src/db.py` | Extend the pre-attach snapshot with catalog/schema/type |
| `app/api/query.py` | Wire the gate; extract per-path refusal helpers; disagreement log; remove replaced helpers |
| `src/remote_query.py` | Wire the gate into `RemoteQueryEngine.execute` |
| `src/access_policy_validate.py` | Refuse foreign-qualified table references |
| `app/api/admin.py`, `app/web/templates/admin_server_config.html`, `docs/CONFIGURATION.md`, `docs/api-reference.md` | New config key and new error codes |
| `changelog.d/sql-reference-gate.md` | Changelog fragment |
| `tests/sql_gate/` | Unit, differential and inventory tests |
| `tests/test_sql_gate_endpoints.py` | Bypass corpus with extra layers patched out, admin path, perf |

---

### Task 1: Parse and walk (`src/sql_gate/parse.py`)

**Files:**
- Create: `src/sql_gate/__init__.py`, `src/sql_gate/parse.py`
- Test: `tests/sql_gate/__init__.py`, `tests/sql_gate/test_parse.py`

**Interfaces:**
- Produces:
  - `Refusal(code: str, status: int, message: str, subject: str | None = None, subject_detail: dict | None = None)` — frozen dataclass; `subject_detail` carries an engine path guard's existing dict detail (Task 6).
  - `RelationRef(catalog: str, schema: str, name: str, written: str)` — lower-cased parts, `written` is the dotted form as parsed (for messages).
  - `FunctionRef(name: str, kind: Literal["scalar", "table"])` — lower-cased, schema/catalog qualifier dropped.
  - `ParsedSql(relations: tuple[RelationRef, ...], functions: tuple[FunctionRef, ...], show_unqualified: bool)`.
  - `parse_sql(sql: str, *, max_bytes: int) -> ParsedSql | Refusal`.
  - Codes produced here: `sql_too_long_to_inspect` (413), `sql_not_parseable` (400), `sql_not_inspectable` (400), `sql_not_select` (400), `sql_multi_statement` (400).

- [ ] **Step 1: Write the failing tests**

```python
import pytest

from src.sql_gate.parse import FunctionRef, ParsedSql, Refusal, RelationRef, parse_sql

BIG = 256 * 1024


def _rel(parsed):
    assert isinstance(parsed, ParsedSql), parsed
    return {(r.catalog, r.schema, r.name) for r in parsed.relations}


def _fn(parsed):
    assert isinstance(parsed, ParsedSql), parsed
    return {(f.name, f.kind) for f in parsed.functions}


def test_relations_in_every_part():
    parsed = parse_sql("SELECT * FROM a, main.b, c.s.d WHERE x IN (SELECT y FROM e)", max_bytes=BIG)
    assert _rel(parsed) == {("", "", "a"), ("", "main", "b"), ("c", "s", "d"), ("", "", "e")}


def test_identifiers_are_lower_cased():
    parsed = parse_sql('SELECT * FROM "Orders" JOIN MAIN.Items USING (id)', max_bytes=BIG)
    assert _rel(parsed) == {("", "", "orders"), ("", "main", "items")}


def test_cte_hides_only_where_visible():
    parsed = parse_sql("WITH a AS (SELECT * FROM b), b AS (SELECT 1) SELECT * FROM a, b", max_bytes=BIG)
    assert _rel(parsed) == {("", "", "b")}


def test_cte_name_used_before_definition_is_the_real_table():
    parsed = parse_sql("WITH x AS (SELECT * FROM secret), secret AS (SELECT 1) SELECT * FROM x", max_bytes=BIG)
    assert ("", "", "secret") in _rel(parsed)


def test_non_recursive_self_reference_is_the_real_table():
    parsed = parse_sql("WITH t AS (SELECT * FROM t) SELECT * FROM t", max_bytes=BIG)
    assert _rel(parsed) == {("", "", "t")}


def test_recursive_cte_sees_itself():
    sql = "WITH RECURSIVE r AS (SELECT 1 AS n UNION ALL SELECT n + 1 FROM r WHERE n < 3) SELECT * FROM r"
    assert _rel(parse_sql(sql, max_bytes=BIG)) == set()


def test_qualified_name_is_never_a_cte():
    parsed = parse_sql("WITH t AS (SELECT 1) SELECT * FROM main.t", max_bytes=BIG)
    assert _rel(parsed) == {("", "main", "t")}


def test_nested_cte_scope_does_not_leak_out():
    sql = "SELECT * FROM (WITH t AS (SELECT 1) SELECT * FROM t) q, t"
    assert _rel(parse_sql(sql, max_bytes=BIG)) == {("", "", "t")}


def test_functions_with_kind():
    parsed = parse_sql(
        "SELECT upper(a), count(*), row_number() OVER () FROM range(3) r, t WHERE a LIKE 'x%'",
        max_bytes=BIG,
    )
    assert {("upper", "scalar"), ("count_star", "scalar"), ("row_number", "scalar"), ("range", "table"), ("~~", "scalar")} <= _fn(parsed)


def test_function_qualifier_is_dropped():
    assert ("upper", "scalar") in _fn(parse_sql("SELECT system.main.upper('a')", max_bytes=BIG))


def test_file_string_is_a_relation():
    assert _rel(parse_sql("SELECT * FROM 'data/x.parquet'", max_bytes=BIG)) == {("", "", "data/x.parquet")}


def test_describe_and_summarize_report_their_table():
    assert _rel(parse_sql("DESCRIBE t", max_bytes=BIG)) == {("", "", "t")}
    assert _rel(parse_sql("SUMMARIZE SELECT * FROM u", max_bytes=BIG)) == {("", "", "u")}


def test_show_tables_is_flagged():
    parsed = parse_sql("SHOW TABLES", max_bytes=BIG)
    assert isinstance(parsed, ParsedSql) and parsed.show_unqualified


@pytest.mark.parametrize(
    ("sql", "code", "status"),
    [
        ("SELEC 1", "sql_not_parseable", 400),
        ("PIVOT t ON b USING sum(a)", "sql_not_inspectable", 400),
        ("  -- note\n pivot t on b using sum(a)", "sql_not_inspectable", 400),
        ("INSERT INTO t VALUES (1)", "sql_not_select", 400),
        ("SELECT 1; SELECT 2", "sql_multi_statement", 400),
    ],
)
def test_refusals(sql, code, status):
    refusal = parse_sql(sql, max_bytes=BIG)
    assert isinstance(refusal, Refusal)
    assert (refusal.code, refusal.status) == (code, status)


def test_pivot_hint_names_the_rewrite():
    refusal = parse_sql("PIVOT t ON b USING sum(a)", max_bytes=BIG)
    assert "CASE WHEN" in refusal.message and "GROUP BY" in refusal.message


def test_length_limit_is_bytes_and_exact():
    head = "SELECT '"
    tail = "'"
    at_limit = head + "x" * (BIG - len(head) - len(tail)) + tail
    assert isinstance(parse_sql(at_limit, max_bytes=BIG), ParsedSql)
    over = head + "x" * (BIG - len(head) - len(tail) + 1) + tail
    refusal = parse_sql(over, max_bytes=BIG)
    assert isinstance(refusal, Refusal) and (refusal.code, refusal.status) == ("sql_too_long_to_inspect", 413)


def test_trailing_semicolon_is_one_statement():
    assert isinstance(parse_sql("SELECT 1;", max_bytes=BIG), ParsedSql)


def test_deep_nesting_does_not_recurse():
    sql = "SELECT " + "(" * 900 + "1" + ")" * 900
    assert isinstance(parse_sql(sql, max_bytes=BIG), ParsedSql)


def test_walk_failure_is_a_refusal(monkeypatch):
    import src.sql_gate.parse as parse_module

    monkeypatch.setattr(parse_module, "_walk", lambda document: (_ for _ in ()).throw(RuntimeError("boom")))
    refusal = parse_sql("SELECT 1", max_bytes=BIG)
    assert isinstance(refusal, Refusal) and refusal.code == "sql_not_inspectable"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/pytest tests/sql_gate/test_parse.py -q`
Expected: FAIL — `ModuleNotFoundError: No module named 'src.sql_gate'`

- [ ] **Step 3: Implement `src/sql_gate/parse.py`**

```python
from __future__ import annotations

import json
import threading
from dataclasses import dataclass
from typing import Any, Literal

import duckdb

from src.duckdb_conn import _open_duckdb

_PIVOT_MESSAGE = (
    "PIVOT and UNPIVOT statements cannot be checked against your access rules, so they are refused. "
    "Rewrite the PIVOT as an aggregate with CASE WHEN per column and GROUP BY, "
    "for example SUM(CASE WHEN b = 1 THEN a END) AS b_1 ... GROUP BY <keys>."
)
_NOT_SELECT_MESSAGE = (
    "Only read-only SELECT/WITH statements are allowed; query registered views by name instead."
)
_MULTI_STATEMENT_MESSAGE = (
    "Only single SELECT queries are allowed; this statement contains more than one."
)
_UNINSPECTABLE_MESSAGE = (
    "This statement could not be checked against your access rules, so it is refused. "
    "Simplify it (split it into smaller queries) and try again."
)


@dataclass(frozen=True)
class Refusal:
    code: str
    status: int
    message: str
    subject: str | None = None
    subject_detail: dict | None = None


@dataclass(frozen=True)
class RelationRef:
    catalog: str
    schema: str
    name: str
    written: str


@dataclass(frozen=True)
class FunctionRef:
    name: str
    kind: Literal["scalar", "table"]


@dataclass(frozen=True)
class ParsedSql:
    relations: tuple[RelationRef, ...]
    functions: tuple[FunctionRef, ...]
    show_unqualified: bool


_CONN: duckdb.DuckDBPyConnection | None = None
_CONN_LOCK = threading.Lock()


def _connection() -> duckdb.DuckDBPyConnection:
    global _CONN
    with _CONN_LOCK:
        if _CONN is None:
            _CONN = _open_duckdb(":memory:")
    return _CONN


def _serialize(sql: str) -> dict[str, Any]:
    cursor = _connection().cursor()
    try:
        row = cursor.execute("SELECT json_serialize_sql(?)", [sql]).fetchone()
    finally:
        cursor.close()
    return json.loads(row[0])


def _first_keyword(sql: str) -> str:
    for start, kind in duckdb.tokenize(sql):
        if kind == duckdb.token_type.comment:
            continue
        end = start
        while end < len(sql) and (sql[end].isalnum() or sql[end] == "_"):
            end += 1
        return sql[start:end].lower()
    return ""


def _classify_unserializable(sql: str, error_message: str) -> Refusal:
    if "Only SELECT statements" not in error_message:
        return Refusal("sql_not_parseable", 400, error_message)
    if _first_keyword(sql) in {"pivot", "unpivot", "pivot_wider", "pivot_longer"}:
        return Refusal("sql_not_inspectable", 400, _PIVOT_MESSAGE)
    try:
        statements = _connection().cursor().extract_statements(sql)
    except duckdb.Error as exc:
        return Refusal("sql_not_parseable", 400, str(exc))
    if len(statements) > 1:
        return Refusal("sql_multi_statement", 400, _MULTI_STATEMENT_MESSAGE)
    return Refusal("sql_not_select", 400, _NOT_SELECT_MESSAGE)


def _cte_entries(node: dict[str, Any]) -> list[tuple[str, dict[str, Any], bool]]:
    cte_map = node.get("cte_map")
    if not isinstance(cte_map, dict):
        return []
    entries = []
    for item in cte_map.get("map") or []:
        name = str(item.get("key") or "").lower()
        query = (item.get("value") or {}).get("query") or {}
        inner = query.get("node") if isinstance(query, dict) else None
        recursive = isinstance(inner, dict) and inner.get("type") == "RECURSIVE_CTE_NODE"
        entries.append((name, query, recursive))
    return entries


def _written(catalog: str, schema: str, name: str) -> str:
    return ".".join(part for part in (catalog, schema, name) if part)


def _walk(document: dict[str, Any]) -> ParsedSql:
    relations: list[RelationRef] = []
    functions: list[FunctionRef] = []
    show_unqualified = False
    stack: list[tuple[Any, frozenset[str], bool]] = [(document.get("statements"), frozenset(), False)]
    while stack:
        node, visible, in_table_function = stack.pop()
        if isinstance(node, list):
            stack.extend((item, visible, False) for item in node)
            continue
        if not isinstance(node, dict):
            continue
        entries = _cte_entries(node)
        if entries:
            earlier: set[str] = set()
            for name, query, recursive in entries:
                own = {name} if recursive else set()
                stack.append((query, visible | frozenset(earlier) | frozenset(own), False))
                earlier.add(name)
            visible = visible | frozenset(earlier)
        node_type = node.get("type")
        if node_type == "BASE_TABLE":
            catalog = str(node.get("catalog_name") or "").lower()
            schema = str(node.get("schema_name") or "").lower()
            name = str(node.get("table_name") or "").lower()
            if not (not catalog and not schema and name in visible):
                relations.append(RelationRef(catalog, schema, name, _written(catalog, schema, name)))
        elif node_type == "SHOW_REF" and node.get("show_type") == "SHOW_UNQUALIFIED":
            show_unqualified = True
        name = node.get("function_name")
        if isinstance(name, str) and name:
            functions.append(FunctionRef(name.lower(), "table" if in_table_function else "scalar"))
        for key, value in node.items():
            if key == "cte_map":
                continue
            stack.append((value, visible, node_type == "TABLE_FUNCTION" and key == "function"))
    return ParsedSql(tuple(relations), tuple(functions), show_unqualified)


def parse_sql(sql: str, *, max_bytes: int) -> ParsedSql | Refusal:
    if len(sql.encode("utf-8", "surrogatepass")) > max_bytes:
        return Refusal(
            "sql_too_long_to_inspect",
            413,
            f"Refused: the statement is longer than this instance inspects ({max_bytes} bytes, "
            "query.max_inspected_sql_bytes). Split it into smaller queries or ask an admin to raise the limit.",
        )
    try:
        document = _serialize(sql)
    except Exception:
        return Refusal("sql_not_inspectable", 400, _UNINSPECTABLE_MESSAGE)
    if not isinstance(document, dict):
        return Refusal("sql_not_inspectable", 400, _UNINSPECTABLE_MESSAGE)
    if document.get("error"):
        return _classify_unserializable(sql, str(document.get("error_message") or ""))
    statements = document.get("statements")
    if not isinstance(statements, list) or not statements:
        return Refusal("sql_not_inspectable", 400, _UNINSPECTABLE_MESSAGE)
    if len(statements) > 1:
        return Refusal("sql_multi_statement", 400, _MULTI_STATEMENT_MESSAGE)
    try:
        return _walk(document)
    except Exception:
        return Refusal("sql_not_inspectable", 400, _UNINSPECTABLE_MESSAGE)
```

`src/sql_gate/__init__.py` (re-exported surface grows in Task 5):

```python
from src.sql_gate.parse import FunctionRef, ParsedSql, Refusal, RelationRef, parse_sql

__all__ = ["FunctionRef", "ParsedSql", "Refusal", "RelationRef", "parse_sql"]
```

`duckdb.tokenize` in DuckDB 1.5.2 does not emit comment tokens at all (verified), so the `comment` branch is defensive only; `duckdb.token_type.comment` exists.

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/bin/pytest tests/sql_gate/test_parse.py -q`
Expected: PASS (all)

- [ ] **Step 5: Commit**

```bash
git add src/sql_gate/__init__.py src/sql_gate/parse.py tests/sql_gate/__init__.py tests/sql_gate/test_parse.py
git commit -m "feat(sql-gate): parse a statement once into relations and functions"
```

---

### Task 2: Inspection limit setting (`query.max_inspected_sql_bytes`)

**Files:**
- Modify: `src/sql_length.py`
- Modify: `app/api/admin.py` (the `"query"` entry of `_KNOWN_FIELDS`, next to `max_sql_bytes`)
- Modify: `app/web/templates/admin_server_config.html` (the `query:` help entry)
- Modify: `docs/CONFIGURATION.md` (row after `query.max_sql_bytes`)
- Test: `tests/sql_gate/test_inspection_limit.py`

**Interfaces:**
- Produces: `src.sql_length.DEFAULT_MAX_INSPECTED_SQL_BYTES = 262_144`, `src.sql_length.max_inspected_sql_bytes() -> int`.

- [ ] **Step 1: Write the failing test**

```python
from src import sql_length


def test_default(monkeypatch):
    monkeypatch.setattr("app.instance_config.get_value", lambda section, key, default=None: default)
    assert sql_length.max_inspected_sql_bytes() == 262_144


def test_read_per_call(monkeypatch):
    values = iter([1000, 2000])
    monkeypatch.setattr("app.instance_config.get_value", lambda section, key, default=None: next(values))
    assert sql_length.max_inspected_sql_bytes() == 1000
    assert sql_length.max_inspected_sql_bytes() == 2000


def test_invalid_and_non_positive_fall_back(monkeypatch):
    for raw in ("x", 0, -5, None):
        monkeypatch.setattr("app.instance_config.get_value", lambda section, key, default=None, raw=raw: raw)
        assert sql_length.max_inspected_sql_bytes() == 262_144


def test_declared_in_server_config():
    from app.api.admin import _KNOWN_FIELDS

    field = _KNOWN_FIELDS["query"]["max_inspected_sql_bytes"]
    assert field["kind"] == "int" and field["default"] == 262_144
```

- [ ] **Step 2: Run to verify failure**

Run: `.venv/bin/pytest tests/sql_gate/test_inspection_limit.py -q`
Expected: FAIL — `AttributeError: module 'src.sql_length' has no attribute 'max_inspected_sql_bytes'`

- [ ] **Step 3: Implement**

Append to `src/sql_length.py`:

```python
DEFAULT_MAX_INSPECTED_SQL_BYTES = 262_144


def max_inspected_sql_bytes() -> int:
    from app.instance_config import get_value

    raw = get_value("query", "max_inspected_sql_bytes", default=DEFAULT_MAX_INSPECTED_SQL_BYTES)
    try:
        limit = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_MAX_INSPECTED_SQL_BYTES
    return limit if limit > 0 else DEFAULT_MAX_INSPECTED_SQL_BYTES
```

In `app/api/admin.py`, inside `"query": {`, after the `"max_sql_bytes"` entry:

```python
        "max_inspected_sql_bytes": {
            "kind": "int",
            "default": 262_144,
            "hint": (
                "Largest SQL text, in bytes, that is checked against access rules by parsing it. "
                "A longer statement is refused with 413 sql_too_long_to_inspect. Default 262144 "
                "(256 KiB); parsing 1 MiB costs about half a second and 50 MB of memory per request. "
                "Read on every request; a save applies without a restart."
            ),
        },
```

In `admin_server_config.html`, extend the `query` help string with: ` max_inspected_sql_bytes: the largest SQL text, in bytes, that is checked against access rules by parsing it; longer statements are refused with 413 sql_too_long_to_inspect. Default 262144 (256 KiB). Read on every request.`

In `docs/CONFIGURATION.md`, add after the `query.max_sql_bytes` row:

```markdown
| Largest SQL text checked against access rules by parsing, in UTF-8 bytes | `query.max_inspected_sql_bytes` | `262144` (256 KiB) | `src.sql_length.max_inspected_sql_bytes()` |
```

- [ ] **Step 4: Run to verify pass**

Run: `.venv/bin/pytest tests/sql_gate/test_inspection_limit.py tests/test_admin_server_config*.py -q -n 2`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/sql_length.py app/api/admin.py app/web/templates/admin_server_config.html docs/CONFIGURATION.md tests/sql_gate/test_inspection_limit.py
git commit -m "feat(sql-gate): query.max_inspected_sql_bytes, read per request"
```

---

### Task 3: Function allowlist and inventory test

**Files:**
- Create: `scripts/dev/generate_sql_gate_functions.py`
- Create: `src/sql_gate/functions.py`, `src/sql_gate/functions_denied.txt`, `src/sql_gate/functions_allowed.txt` (generated)
- Modify: `pyproject.toml` only if package data needs listing (check how other `.txt` under `src/` ship: `grep -n "package-data\|include" pyproject.toml`; add `"src/sql_gate/*.txt"` the same way if required)
- Test: `tests/sql_gate/test_functions.py`

**Interfaces:**
- Produces: `src.sql_gate.functions.function_allowed(name: str, kind: Literal["scalar", "table"]) -> bool`, `TABLE_FUNCTION_ALLOWLIST: frozenset[str]`, `inventory(conn) -> set[str]`, `GATE_EXTENSIONS: tuple[str, ...]`.

- [ ] **Step 1: Write the failing tests**

```python
import duckdb
import pytest

from src.sql_gate import functions


@pytest.mark.parametrize("name", ["upper", "count_star", "row_number", "+", "~~", "list_transform", "struct_pack", "date_trunc", "json_extract"])
def test_ordinary_scalar_allowed(name):
    assert functions.function_allowed(name, "scalar")


@pytest.mark.parametrize("name", ["getenv", "current_setting", "json_execute_serialized_sql", "glob", "read_csv", "which_secret", "checkpoint", "bigquery_query"])
def test_dangerous_refused(name):
    assert not functions.function_allowed(name, "scalar")
    assert not functions.function_allowed(name, "table")


@pytest.mark.parametrize("name", ["unnest", "range", "generate_series"])
def test_table_allowlist(name):
    assert functions.function_allowed(name, "table")


@pytest.mark.parametrize("name", ["read_parquet", "query", "query_table", "pragma_table_info", "parquet_scan", "duckdb_tables", "sniff_csv"])
def test_other_table_functions_refused(name):
    assert not functions.function_allowed(name, "table")


def test_unknown_function_refused():
    assert not functions.function_allowed("agnes_internal_udf_that_does_not_exist", "scalar")


def test_case_insensitive():
    assert functions.function_allowed("UPPER", "scalar")


def test_every_engine_function_is_classified():
    conn = duckdb.connect()
    for extension in functions.GATE_EXTENSIONS:
        conn.execute(f"LOAD {extension}")
    unclassified = functions.inventory(conn) - functions.ALLOWED - functions.DENIED
    assert not unclassified, (
        f"{len(unclassified)} DuckDB functions are neither allowed nor denied, e.g. {sorted(unclassified)[:20]}. "
        "Add any that reach files, network, settings or the engine to src/sql_gate/functions_denied.txt, "
        "then run scripts/dev/generate_sql_gate_functions.py."
    )


def test_lists_do_not_overlap():
    assert not functions.ALLOWED & functions.DENIED


def test_refused_lists_from_query_py_are_denied():
    from app.api import query

    for name in query._REFUSED_FUNCTIONS:
        assert name in functions.DENIED, name
    for name in functions.inventory(duckdb.connect()):
        if name.startswith(query._REFUSED_FUNCTION_PREFIXES) or name.endswith(query._REFUSED_FUNCTION_SUFFIXES):
            assert name in functions.DENIED, name
```

- [ ] **Step 2: Run to verify failure**

Run: `.venv/bin/pytest tests/sql_gate/test_functions.py -q`
Expected: FAIL — `ImportError: cannot import name 'functions'`

- [ ] **Step 3: Implement**

`src/sql_gate/functions.py`:

```python
from __future__ import annotations

from functools import cache
from pathlib import Path
from typing import Literal

GATE_EXTENSIONS: tuple[str, ...] = ("json", "parquet", "icu")
TABLE_FUNCTION_ALLOWLIST: frozenset[str] = frozenset({"unnest", "range", "generate_series"})
_HERE = Path(__file__).parent


def _read(name: str) -> frozenset[str]:
    lines = (_HERE / name).read_text(encoding="utf-8").splitlines()
    return frozenset(line.strip().lower() for line in lines if line.strip())


@cache
def _allowed() -> frozenset[str]:
    return _read("functions_allowed.txt")


@cache
def _denied() -> frozenset[str]:
    return _read("functions_denied.txt")


ALLOWED = _allowed()
DENIED = _denied()


def inventory(conn) -> set[str]:
    rows = conn.execute(
        "SELECT DISTINCT lower(function_name) FROM duckdb_functions() "
        "WHERE function_type IN ('scalar', 'aggregate', 'macro', 'table', 'pragma', 'table_macro')"
    ).fetchall()
    return {row[0] for row in rows}


def function_allowed(name: str, kind: Literal["scalar", "table"]) -> bool:
    lowered = name.lower()
    if lowered in DENIED:
        return False
    if kind == "table":
        return lowered in TABLE_FUNCTION_ALLOWLIST
    return lowered in ALLOWED
```

`scripts/dev/generate_sql_gate_functions.py`:

```python
from __future__ import annotations

from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parents[2]
GATE = ROOT / "src" / "sql_gate"


def main() -> None:
    from src.sql_gate.functions import GATE_EXTENSIONS, TABLE_FUNCTION_ALLOWLIST

    conn = duckdb.connect()
    for extension in GATE_EXTENSIONS:
        conn.execute(f"LOAD {extension}")
    denied = {line.strip().lower() for line in (GATE / "functions_denied.txt").read_text().splitlines() if line.strip()}
    rows = conn.execute(
        "SELECT lower(function_name), function_type FROM duckdb_functions()"
    ).fetchall()
    table_like = {name for name, kind in rows if kind in ("table", "pragma", "table_macro")}
    allowed = {
        name
        for name, kind in rows
        if kind in ("scalar", "aggregate", "macro") and name not in denied and name not in table_like
    }
    allowed |= TABLE_FUNCTION_ALLOWLIST - denied
    unclassified = {name for name, _ in rows} - allowed - denied
    denied |= unclassified & table_like
    (GATE / "functions_allowed.txt").write_text("".join(f"{name}\n" for name in sorted(allowed)))
    (GATE / "functions_denied.txt").write_text("".join(f"{name}\n" for name in sorted(denied)))


if __name__ == "__main__":
    main()
```

Seed `src/sql_gate/functions_denied.txt` before running the generator. It must contain, one per line:
- every name in `app.api.query._REFUSED_FUNCTIONS`;
- every function in the `duckdb_functions()` inventory whose name starts with one of `_REFUSED_FUNCTION_PREFIXES` or ends with one of `_REFUSED_FUNCTION_SUFFIXES` (produce the list with a one-off `.venv/bin/python -c` over the inventory, then paste);
- these settings/system/network functions: `getenv`, `current_setting`, `set_variable`, `getvariable`, `current_database`, `current_schema`, `current_schemas`, `current_catalog`, `pg_get_viewdef`, `pg_get_constraintdef`, `has_any_column_privilege`, `has_column_privilege`, `has_database_privilege`, `has_foreign_data_wrapper_privilege`, `has_function_privilege`, `has_language_privilege`, `has_schema_privilege`, `has_sequence_privilege`, `has_server_privilege`, `has_table_privilege`, `has_tablespace_privilege`, `pg_has_role`, `version`, `nextval`, `currval`, `txid_current`, `current_query`, `current_user`, `session_user`, `user`, `export_aggregate_state`, `finalize`, `combine`, `json_serialize_sql`, `json_deserialize_sql`, `json_serialize_plan`, `error`, `query`, `query_table`, `sql_auto_complete`, `test_all_types`, `test_vector_types`, `summary`, `repeat_row`, `check_peg_parser`, `enumerate`, `load_aws_credentials`, `httpfs_http_get`.
Any name in that list absent from the installed engine is harmless; keep it (the list is read case-insensitively and a future version may add it).

Then run the generator once and commit both files.

- [ ] **Step 4: Run to verify pass**

Run: `.venv/bin/python scripts/dev/generate_sql_gate_functions.py && .venv/bin/pytest tests/sql_gate/test_functions.py -q`
Expected: PASS. If `test_every_engine_function_is_classified` fails, the generator was not run; if `test_dangerous_refused` fails for a name, add it to the denied file and re-run the generator.

- [ ] **Step 5: Commit**

```bash
git add src/sql_gate/functions.py src/sql_gate/functions_allowed.txt src/sql_gate/functions_denied.txt scripts/dev/generate_sql_gate_functions.py tests/sql_gate/test_functions.py
git commit -m "feat(sql-gate): generated function allowlist with an inventory guard"
```

---

### Task 4: Catalog view and name resolution

**Precondition:** PR #3625 merged; `git log origin/main --oneline | grep -i "master-view inventory"` shows it. Merge `origin/main` into the branch first.

**Files:**
- Modify: `src/db.py` (`snapshot_local_views`, `local_view_names`; add `local_relations`)
- Create: `src/sql_gate/catalog_view.py`
- Test: `tests/sql_gate/test_catalog_view.py`, `tests/sql_gate/test_resolution_matches_duckdb.py`

**Interfaces:**
- Consumes: `RelationRef` (Task 1).
- Produces:
  - `src.db.local_relations(conn) -> set[tuple[str, str, str, str]]` — `(catalog, schema, name, kind)` lower-cased, `kind in {"view", "table"}`, from the pre-attach snapshot, with the old listing as fallback.
  - `CatalogView(default_catalog: str, default_schemas: frozenset[str], relations: frozenset[tuple[str, str, str]], catalogs: Mapping[str, str], temp_names: frozenset[str])` — `catalogs` maps attached catalog name → kind: `"default"`, `"extract"`, `"remote"`, `"system"`.
  - `CatalogView.from_connection(conn, *, extra_default_names: Iterable[str]) -> CatalogView`.
  - `ResolvedRelation(ref: RelationRef, catalog: str, schema: str, name: str, place: Literal["default", "extract", "remote", "system", "file", "unknown"])`.
  - `resolve(ref: RelationRef, view: CatalogView) -> ResolvedRelation`.

- [ ] **Step 1: Write the failing unit tests (`test_catalog_view.py`)**

```python
from src.sql_gate.catalog_view import CatalogView, resolve
from src.sql_gate.parse import RelationRef

VIEW = CatalogView(
    default_catalog="server",
    default_schemas=frozenset({"main", "information_schema", "pg_catalog"}),
    relations=frozenset({("server", "main", "orders"), ("server", "main", "items"), ("jira", "main", "issues")}),
    catalogs={"server": "default", "jira": "extract", "bq": "remote", "sf": "remote", "system": "system", "temp": "system"},
    temp_names=frozenset({"_agnes_local_views"}),
)


def _r(catalog, schema, name):
    return resolve(RelationRef(catalog, schema, name, ".".join(p for p in (catalog, schema, name) if p)), VIEW)


def test_unqualified_default():
    r = _r("", "", "orders")
    assert (r.place, r.catalog, r.schema, r.name) == ("default", "server", "main", "orders")


def test_unqualified_unknown():
    assert _r("", "", "nope").place == "unknown"


def test_unqualified_temp_name_is_system():
    assert _r("", "", "_agnes_local_views").place == "system"


def test_two_part_schema_first():
    assert _r("", "main", "orders").place == "default"
    assert _r("", "information_schema", "tables").place == "system"


def test_two_part_catalog_when_not_a_schema():
    r = _r("", "jira", "issues")
    assert (r.place, r.catalog, r.schema) == ("extract", "jira", "main")


def test_two_part_schema_wins_over_catalog_of_same_name():
    view = CatalogView(
        default_catalog="server",
        default_schemas=frozenset({"main", "jira"}),
        relations=frozenset({("server", "jira", "issues")}),
        catalogs={"server": "default", "jira": "extract"},
        temp_names=frozenset(),
    )
    r = resolve(RelationRef("", "jira", "issues", "jira.issues"), view)
    assert (r.place, r.catalog, r.schema) == ("default", "server", "jira")


def test_three_part():
    assert _r("jira", "main", "issues").place == "extract"
    assert _r("bq", "ds", "t").place == "remote"
    assert _r("system", "main", "duckdb_tables").place == "system"
    assert _r("nope", "main", "t").place == "unknown"


def test_default_catalog_named_explicitly():
    assert _r("server", "main", "orders").place == "default"


def test_file_like_names():
    for name in ("x.parquet", "data/x.csv", "s3://b/k", "*.json", "f.csv.gz"):
        assert _r("", "", name).place == "file", name


def test_system_prefixed_names():
    for name in ("duckdb_tables", "sqlite_master", "pragma_table_info"):
        assert _r("", "", name).place == "system", name
```

- [ ] **Step 2: Run to verify failure**

Run: `.venv/bin/pytest tests/sql_gate/test_catalog_view.py -q`
Expected: FAIL — `ModuleNotFoundError: No module named 'src.sql_gate.catalog_view'`

- [ ] **Step 3: Extend the snapshot in `src/db.py`**

Replace the two snapshot functions from #3625 with (keep `LOCAL_VIEWS_SNAPSHOT`, `discard_local_views_snapshot` unchanged):

```python
_LOCAL_VIEWS_LISTING = (
    "SELECT lower(table_catalog) AS table_catalog, lower(table_schema) AS table_schema, "
    "table_name, table_type FROM information_schema.tables"
)


def snapshot_local_views(conn: duckdb.DuckDBPyConnection) -> None:
    try:
        conn.execute(f"CREATE OR REPLACE TEMP TABLE _agnes_local_views AS {_LOCAL_VIEWS_LISTING}")
    except duckdb.Error:
        logger.warning(
            "Could not snapshot the local view inventory on this connection; "
            "the catalog RBAC check will list views after the remote catalogs are attached",
            exc_info=True,
        )


def _local_listing(conn) -> list[tuple]:
    try:
        return conn.execute(
            f"SELECT table_catalog, table_schema, table_name, table_type FROM {LOCAL_VIEWS_SNAPSHOT}"
        ).fetchall()
    except duckdb.CatalogException:
        return conn.execute(_LOCAL_VIEWS_LISTING).fetchall()


def local_view_names(conn) -> set[str]:
    return {name for (_catalog, _schema, name, kind) in _local_listing(conn) if kind == "VIEW"}


def local_relations(conn) -> set[tuple[str, str, str, str]]:
    return {
        (catalog, schema, name.lower(), "view" if kind == "VIEW" else "table")
        for (catalog, schema, name, kind) in _local_listing(conn)
    }
```

Run the #3625 tests to prove `local_view_names` is unchanged: `.venv/bin/pytest tests/test_local_views_snapshot.py -q`.

The DuckLake reader (`src/ducklake_session.py`) also calls `_reattach_remote_extensions` after attaching `lake`. Check whether #3625 snapshots there too; if not, call `snapshot_local_views(conn)` right after `USE lake` and before `_reattach_remote_extensions`, and add a case to `tests/test_local_views_snapshot.py` that asserts the snapshot exists on a DuckLake reader cursor (copy the DuckLake fixture from the existing DuckLake tests: `grep -rln "get_ducklake_read" tests/`).

- [ ] **Step 4: Implement `src/sql_gate/catalog_view.py`**

```python
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, Literal, Mapping

from src.sql_gate.parse import RelationRef

Place = Literal["default", "extract", "remote", "system", "file", "unknown"]
_SYSTEM_SCHEMAS = frozenset({"information_schema", "pg_catalog"})
_SYSTEM_NAME_PREFIXES = ("duckdb_", "sqlite_", "pragma_")
_FILE_LIKE = re.compile(r"[./\\:*?]")


@dataclass(frozen=True)
class CatalogView:
    default_catalog: str
    default_schemas: frozenset[str]
    relations: frozenset[tuple[str, str, str]]
    catalogs: Mapping[str, str]
    temp_names: frozenset[str]

    @classmethod
    def from_connection(cls, conn, *, extra_default_names: Iterable[str]) -> "CatalogView":
        from src.db import local_relations

        default_catalog = str(conn.execute("SELECT current_database()").fetchone()[0]).lower()
        databases = conn.execute("SELECT lower(database_name), type, internal FROM duckdb_databases()").fetchall()
        catalogs: dict[str, str] = {}
        for name, kind, internal in databases:
            if name == default_catalog:
                catalogs[name] = "default"
            elif internal or name in {"system", "temp"}:
                catalogs[name] = "system"
            elif kind == "duckdb":
                catalogs[name] = "extract"
            else:
                catalogs[name] = "remote"
        listed = local_relations(conn)
        relations = {(c, s, n) for (c, s, n, _kind) in listed}
        relations |= {(default_catalog, "main", name.lower()) for name in extra_default_names if name}
        schemas = {s for (c, s, _n, _k) in listed if c == default_catalog} | {"main"}
        temp_names = frozenset({"_agnes_local_views"})
        return cls(default_catalog, frozenset(schemas), frozenset(relations), catalogs, temp_names)


@dataclass(frozen=True)
class ResolvedRelation:
    ref: RelationRef
    catalog: str
    schema: str
    name: str
    place: Place


def _place_in(view: CatalogView, catalog: str, schema: str, name: str) -> Place:
    kind = view.catalogs.get(catalog)
    if kind is None:
        return "unknown"
    if kind == "system" or schema in _SYSTEM_SCHEMAS or name.startswith(_SYSTEM_NAME_PREFIXES):
        return "system"
    if kind == "default":
        return "default" if (catalog, schema, name) in view.relations else "unknown"
    return kind


def resolve(ref: RelationRef, view: CatalogView) -> ResolvedRelation:
    catalog, schema, name = ref.catalog, ref.schema, ref.name
    if not catalog and not schema:
        if _FILE_LIKE.search(name):
            return ResolvedRelation(ref, "", "", name, "file")
        if name in view.temp_names or name.startswith(_SYSTEM_NAME_PREFIXES):
            return ResolvedRelation(ref, "temp", "main", name, "system")
        return ResolvedRelation(ref, view.default_catalog, "main", name, _place_in(view, view.default_catalog, "main", name))
    if not catalog:
        if schema in view.default_schemas or schema in _SYSTEM_SCHEMAS:
            return ResolvedRelation(ref, view.default_catalog, schema, name, _place_in(view, view.default_catalog, schema, name))
        return ResolvedRelation(ref, schema, "main", name, _place_in(view, schema, "main", name))
    return ResolvedRelation(ref, catalog, schema, name, _place_in(view, catalog, schema, name))
```

- [ ] **Step 5: Run unit tests**

Run: `.venv/bin/pytest tests/sql_gate/test_catalog_view.py tests/test_local_views_snapshot.py -q`
Expected: PASS

- [ ] **Step 6: Write the differential test (`test_resolution_matches_duckdb.py`)**

It builds a real connection with the same shape (default catalog file with views in `main` and in a second schema `jira`, an attached extract catalog `jira` and one named `sales`, a temp table), generates references and compares the gate's triple with the table DuckDB actually binds (read from `EXPLAIN` output's `Table:` / view expansion is avoided by using base tables in the fixture so `EXPLAIN` prints the scanned table).

```python
import itertools
import re

import duckdb
import pytest

from src.sql_gate.catalog_view import CatalogView, resolve
from src.sql_gate.parse import ParsedSql, parse_sql


@pytest.fixture
def conn(tmp_path):
    default = tmp_path / "server.duckdb"
    c = duckdb.connect(str(default))
    c.execute("CREATE TABLE main.orders(a INT)")
    c.execute("CREATE SCHEMA jira")
    c.execute("CREATE TABLE jira.issues(a INT)")
    for extract in ("jira", "sales"):
        path = tmp_path / f"{extract}.duckdb"
        e = duckdb.connect(str(path))
        e.execute("CREATE TABLE main.issues(a INT)")
        e.execute("CREATE TABLE main.orders(a INT)")
        e.close()
        c.execute(f"ATTACH '{path}' AS {extract} (READ_ONLY)")
    c.execute("CREATE TEMP TABLE _agnes_local_views AS SELECT 1 AS a")
    yield c
    c.close()


def _bound_table(conn, sql):
    plan = "\n".join(row[1] for row in conn.execute("EXPLAIN " + sql).fetchall())
    match = re.search(r"Table:\s*(\S+)", plan)
    return match.group(1).lower() if match else None


NAMES = ["orders", "issues", "ORDERS", '"Issues"']
PREFIXES = ["", "main.", "jira.", "sales.", "server.main.", "jira.main.", "server.jira.", "Main.", '"jira".']


@pytest.mark.parametrize(("prefix", "name"), list(itertools.product(PREFIXES, NAMES)))
def test_gate_resolves_like_duckdb(conn, prefix, name):
    sql = f"SELECT * FROM {prefix}{name}"
    try:
        bound = _bound_table(conn, sql)
    except duckdb.CatalogException:
        bound = None
    view = CatalogView.from_connection(conn, extra_default_names=[])
    parsed = parse_sql(sql, max_bytes=1 << 20)
    assert isinstance(parsed, ParsedSql)
    resolved = resolve(parsed.relations[0], view)
    if bound is None:
        assert resolved.place in {"unknown", "system"}, (sql, resolved)
    else:
        assert resolved.place != "unknown", (sql, bound)
        assert resolved.name == bound.split(".")[-1], (sql, bound, resolved)


def test_cte_shadow_matches_duckdb(conn):
    sql = "WITH x AS (SELECT * FROM orders), orders AS (SELECT 2 AS a) SELECT * FROM x"
    parsed = parse_sql(sql, max_bytes=1 << 20)
    assert [r.name for r in parsed.relations] == ["orders"]
    assert _bound_table(conn, sql) is not None
```

If `EXPLAIN` in the installed DuckDB prints the table differently (no `Table:` line), print one plan with `.venv/bin/python` and adapt `_bound_table`'s regex to the actual line (the plan's table-scan node names the table); do not weaken the assertion.

- [ ] **Step 7: Run differential test**

Run: `.venv/bin/pytest tests/sql_gate/test_resolution_matches_duckdb.py -q`
Expected: PASS. A failure means the gate and DuckDB disagree; fix `resolve`, never the expectation.

- [ ] **Step 8: Commit**

```bash
git add src/db.py src/sql_gate/catalog_view.py tests/sql_gate/test_catalog_view.py tests/sql_gate/test_resolution_matches_duckdb.py
git commit -m "feat(sql-gate): resolve names the way DuckDB binds them"
```

---

### Task 5: Authorization and the public `check_sql`

**Files:**
- Create: `src/sql_gate/authorization.py`
- Modify: `src/sql_gate/__init__.py`
- Test: `tests/sql_gate/test_authorize.py`

**Interfaces:**
- Consumes: `parse_sql` (Task 1), `max_inspected_sql_bytes` (Task 2), `function_allowed` (Task 3), `CatalogView`, `resolve`, `ResolvedRelation` (Task 4).
- Produces:
  - `GatePrincipal(is_admin: bool, readable_views: frozenset[str], internal_readable: Callable[[str], bool], source_path_refusal: Callable[[str, str, str], Refusal | None])` — `source_path_refusal(catalog, schema, name)`.
  - `authorize(parsed: ParsedSql, resolved: Sequence[ResolvedRelation], principal: GatePrincipal) -> Refusal | None`.
  - `check_sql(sql: str, *, view: CatalogView, principal: GatePrincipal) -> ParsedSql | Refusal` — parse, resolve, authorize; returns the parsed statement on success (callers reuse it, Task 8).
  - `refusal_to_http(refusal: Refusal) -> HTTPException` — in `src/sql_gate/__init__.py`, lazily importing FastAPI.
  - Codes produced here: `sql_reference_not_allowed` (403, detail = `table_not_in_stack_message(name)` string for default-catalog names; the existing extract-catalog string for extract refs), `sql_reference_not_found` (400, admins), `sql_catalog_metadata` (400, `_CATALOG_METADATA_MESSAGE`), `sql_file_reference` (400), `sql_function_not_allowed` (400).

- [ ] **Step 1: Write the failing tests**

```python
import pytest

from src.sql_gate import GatePrincipal, Refusal, check_sql, refusal_to_http
from src.sql_gate.catalog_view import CatalogView
from src.sql_gate.parse import ParsedSql

VIEW = CatalogView(
    default_catalog="server",
    default_schemas=frozenset({"main"}),
    relations=frozenset({("server", "main", n) for n in ("orders", "secret", "agnes_sessions", "passthrough_t")}),
    catalogs={"server": "default", "jira": "extract", "sf": "remote", "dbx": "remote", "system": "system"},
    temp_names=frozenset({"_agnes_local_views"}),
)


def _principal(*, admin=False, views=("orders", "passthrough_t"), internal=(), paths=None):
    paths = paths or {}

    def source(catalog, schema, name):
        return paths.get((catalog, schema, name), Refusal("sf_path_access_denied", 403, "denied"))

    return GatePrincipal(
        is_admin=admin,
        readable_views=frozenset(views),
        internal_readable=lambda name: name in internal,
        source_path_refusal=source,
    )


def _check(sql, **kwargs):
    return check_sql(sql, view=VIEW, principal=_principal(**kwargs))


def test_granted_view_passes():
    assert isinstance(_check("SELECT * FROM orders"), ParsedSql)


@pytest.mark.parametrize("sql", ['SELECT * FROM "Orders"', "SELECT * FROM MAIN.orders", "SELECT * FROM server.main.ORDERS"])
def test_case_and_quoting_pass_for_granted(sql):
    assert isinstance(_check(sql), ParsedSql)


@pytest.mark.parametrize("sql", ['SELECT * FROM "Secret"', "SELECT * FROM MAIN.secret", "SELECT * FROM server.main.SECRET"])
def test_case_and_quoting_refused_for_ungranted(sql):
    refusal = _check(sql)
    assert isinstance(refusal, Refusal) and refusal.code == "sql_reference_not_allowed" and refusal.status == 403


def test_unknown_looks_like_ungranted_for_non_admin():
    unknown = _check("SELECT * FROM does_not_exist")
    ungranted = _check("SELECT * FROM secret")
    assert unknown.code == ungranted.code == "sql_reference_not_allowed"


def test_unknown_for_admin_is_not_found():
    refusal = _check("SELECT * FROM does_not_exist", admin=True)
    assert (refusal.code, refusal.status) == ("sql_reference_not_found", 400)


def test_admin_reads_extract_catalog():
    assert isinstance(_check("SELECT * FROM jira.main.issues", admin=True), ParsedSql)


def test_non_admin_extract_catalog_refused():
    refusal = _check("SELECT * FROM jira.main.issues")
    assert refusal.code == "sql_reference_not_allowed" and "un-granted source catalog" in refusal.message


def test_granted_passthrough_by_name_passes():
    assert isinstance(_check("SELECT * FROM passthrough_t"), ParsedSql)


def test_source_path_uses_engine_decision():
    ok = _check("SELECT * FROM sf.s.t", paths={("sf", "s", "t"): None})
    assert isinstance(ok, ParsedSql)
    refused = _check("SELECT * FROM sf.s.t")
    assert refused.code == "sf_path_access_denied"


def test_internal_table_uses_internal_check():
    assert isinstance(_check("SELECT * FROM agnes_sessions", internal=("agnes_sessions",)), ParsedSql)
    assert _check("SELECT * FROM agnes_sessions").code == "sql_reference_not_allowed"


@pytest.mark.parametrize("admin", [False, True])
@pytest.mark.parametrize("sql", ["SELECT * FROM information_schema.tables", "SELECT * FROM duckdb_tables", "SHOW TABLES", "SELECT * FROM _agnes_local_views", "SELECT * FROM system.main.duckdb_settings"])
def test_metadata_refused_for_everyone(sql, admin):
    refusal = _check(sql, admin=admin)
    assert (refusal.code, refusal.status) == ("sql_catalog_metadata", 400)


@pytest.mark.parametrize("admin", [False, True])
def test_files_refused_for_everyone(admin):
    refusal = _check("SELECT * FROM 'x.parquet'", admin=admin)
    assert (refusal.code, refusal.status) == ("sql_file_reference", 400)


@pytest.mark.parametrize("admin", [False, True])
@pytest.mark.parametrize("sql", ["SELECT * FROM read_csv('x')", "SELECT getenv('HOME')", "SELECT * FROM glob('*')", "SELECT * FROM query('select 1')"])
def test_functions_refused_for_everyone(sql, admin):
    refusal = _check(sql, admin=admin)
    assert (refusal.code, refusal.status) == ("sql_function_not_allowed", 400)


def test_cte_shadowing_from_earlier_cte_is_checked():
    sql = "WITH x AS (SELECT * FROM secret), secret AS (SELECT * FROM orders) SELECT * FROM x"
    assert _check(sql).code == "sql_reference_not_allowed"


def test_internal_failure_is_a_refusal(monkeypatch):
    import src.sql_gate.authorization as authorize_module

    monkeypatch.setattr(authorize_module, "resolve", lambda ref, view: (_ for _ in ()).throw(RuntimeError("x")))
    refusal = _check("SELECT * FROM orders")
    assert isinstance(refusal, Refusal) and refusal.code == "sql_not_inspectable"


def test_refusal_to_http_keeps_string_detail_for_stack_message():
    exc = refusal_to_http(_check("SELECT * FROM secret"))
    assert exc.status_code == 403 and isinstance(exc.detail, str)


def test_refusal_to_http_new_codes_are_dicts():
    exc = refusal_to_http(_check("SELECT getenv('x')"))
    assert exc.detail == {"error": "sql_function_not_allowed", "message": exc.detail["message"], "function": "getenv"}
```

- [ ] **Step 2: Run to verify failure**

Run: `.venv/bin/pytest tests/sql_gate/test_authorize.py -q`
Expected: FAIL — `ImportError: cannot import name 'GatePrincipal'`

- [ ] **Step 3: Implement `src/sql_gate/authorization.py`**

```python
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Sequence

from src.sql_gate.catalog_view import CatalogView, ResolvedRelation, resolve
from src.sql_gate.functions import function_allowed
from src.sql_gate.parse import ParsedSql, Refusal, parse_sql

_EXTRACT_CATALOG_MESSAGE = (
    "query references an un-granted source catalog directly; use the granted table name (unqualified) instead"
)
_FILE_MESSAGE = (
    "Files and paths cannot be read in a query. Register the data as a table and query it by name."
)
_FUNCTION_MESSAGE = (
    "The function {name!r} is not allowed in a query. Functions that read files, list directories, inspect "
    "the engine, change settings or run SQL given as a string are refused; query registered views by name."
)


@dataclass(frozen=True)
class GatePrincipal:
    is_admin: bool
    readable_views: frozenset[str]
    internal_readable: Callable[[str], bool]
    source_path_refusal: Callable[[str, str, str], Refusal | None]


def _metadata_refusal() -> Refusal:
    from app.api.query import _CATALOG_METADATA_MESSAGE

    return Refusal("sql_catalog_metadata", 400, _CATALOG_METADATA_MESSAGE)


def _not_in_stack(name: str) -> Refusal:
    from src.rbac import table_not_in_stack_message

    return Refusal("sql_reference_not_allowed", 403, table_not_in_stack_message(name), subject=name)


def _relation_refusal(relation: ResolvedRelation, principal: GatePrincipal) -> Refusal | None:
    from connectors.internal.access import is_internal_table

    place = relation.place
    if place == "system":
        return _metadata_refusal()
    if place == "file":
        return Refusal("sql_file_reference", 400, _FILE_MESSAGE, subject=relation.ref.written)
    if place == "unknown":
        if principal.is_admin:
            return Refusal(
                "sql_reference_not_found",
                400,
                f"{relation.ref.written!r} does not exist on this instance.",
                subject=relation.ref.written,
            )
        return _not_in_stack(relation.ref.written)
    if place == "remote":
        return principal.source_path_refusal(relation.catalog, relation.schema, relation.name)
    if principal.is_admin:
        return None
    if place == "extract":
        return Refusal("sql_reference_not_allowed", 403, _EXTRACT_CATALOG_MESSAGE, subject=relation.ref.written)
    if is_internal_table(relation.name):
        return None if principal.internal_readable(relation.name) else _not_in_stack(relation.name)
    if relation.schema == "main" and relation.name in principal.readable_views:
        return None
    return _not_in_stack(relation.ref.written)


def authorize(
    parsed: ParsedSql, resolved: Sequence[ResolvedRelation], principal: GatePrincipal
) -> Refusal | None:
    if parsed.show_unqualified:
        return _metadata_refusal()
    for relation in resolved:
        refusal = _relation_refusal(relation, principal)
        if refusal is not None:
            return refusal
    for function in parsed.functions:
        if not function_allowed(function.name, function.kind):
            return Refusal(
                "sql_function_not_allowed", 400, _FUNCTION_MESSAGE.format(name=function.name), subject=function.name
            )
    return None


def check_sql(sql: str, *, view: CatalogView, principal: GatePrincipal) -> ParsedSql | Refusal:
    from src.sql_length import max_inspected_sql_bytes

    parsed = parse_sql(sql, max_bytes=max_inspected_sql_bytes())
    if isinstance(parsed, Refusal):
        return parsed
    try:
        resolved = [resolve(ref, view) for ref in parsed.relations]
        refusal = authorize(parsed, resolved, principal)
    except Exception:
        from src.sql_gate.parse import _UNINSPECTABLE_MESSAGE

        return Refusal("sql_not_inspectable", 400, _UNINSPECTABLE_MESSAGE)
    return refusal if refusal is not None else parsed
```

`src/sql_gate/__init__.py`:

```python
from __future__ import annotations

from src.sql_gate.authorization import GatePrincipal, authorize, check_sql
from src.sql_gate.catalog_view import CatalogView, ResolvedRelation, resolve
from src.sql_gate.parse import FunctionRef, ParsedSql, Refusal, RelationRef, parse_sql

_STRING_DETAIL_CODES = frozenset({"sql_reference_not_allowed", "sql_catalog_metadata"})
_SUBJECT_KEYS = {
    "sql_function_not_allowed": "function",
    "sql_file_reference": "path",
    "sql_reference_not_found": "table",
}


def refusal_to_http(refusal: Refusal):
    from fastapi import HTTPException

    if refusal.code in _STRING_DETAIL_CODES:
        return HTTPException(status_code=refusal.status, detail=refusal.message)
    if refusal.code.startswith(("sf_path_", "kbc_path_", "bq_path_", "dbx_path_")):
        return HTTPException(status_code=refusal.status, detail=refusal.subject_detail)
    detail = {"error": refusal.code, "message": refusal.message}
    key = _SUBJECT_KEYS.get(refusal.code)
    if key and refusal.subject:
        detail[key] = refusal.subject
    return HTTPException(status_code=refusal.status, detail=detail)


__all__ = [
    "CatalogView",
    "FunctionRef",
    "GatePrincipal",
    "ParsedSql",
    "Refusal",
    "RelationRef",
    "ResolvedRelation",
    "authorize",
    "check_sql",
    "parse_sql",
    "refusal_to_http",
    "resolve",
]
```

- [ ] **Step 4: Run to verify pass**

Run: `.venv/bin/pytest tests/sql_gate -q -n 2`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/sql_gate/__init__.py src/sql_gate/authorization.py src/sql_gate/parse.py tests/sql_gate/test_authorize.py
git commit -m "feat(sql-gate): authorize resolved relations and functions"
```

---

### Task 6: Per-path refusal helpers shared by the old loops and the gate

**Files:**
- Modify: `app/api/query.py` (`_sf_guardrail_inputs`, `_kbc_guardrail_inputs`, `_bq_guardrail_inputs`; new `_sf_path_refusal`, `_kbc_path_refusal`, `_bq_path_refusal`, `_source_path_refusal_for`)
- Test: `tests/test_sql_gate_source_paths.py`

**Interfaces:**
- Produces:
  - `_sf_path_refusal(schema: str, table: str, *, rows: list[dict], repo, is_admin: bool, accessible_set: set | None) -> dict | None` — the body of the existing loop for one path, verbatim, returning the same dicts.
  - `_kbc_path_refusal(bucket: str, table: str, *, rows, repo, is_admin, accessible_set) -> dict | None` — same for kbc.
  - `_bq_path_refusal(dataset: str, table: str, *, rows, repo, is_admin, accessible_set) -> dict | None` — the `BQ_PATH` branch of `_bq_guardrail_inputs` for one path (the dry-run set stays in `_bq_guardrail_inputs`).
  - `_source_path_refusal_for(user, sys_conn, allowed) -> Callable[[str, str, str], Refusal | None]` — dispatches by catalog alias: `bq` → `_bq_path_refusal`, `sf` → `_sf_path_refusal`, `kbc` → `_kbc_path_refusal`, `dbx` → the Databricks per-path check in `connectors.databricks.remote.guardrail_inputs` (extract its per-path part the same way, keeping that module's behaviour), any other remote alias → `Refusal("sql_reference_not_allowed", 403, _EXTRACT_CATALOG_MESSAGE)` for non-admins and `None` for admins. Each returned dict becomes `Refusal(code=detail["reason"], status=403, message=detail.get("hint", detail["reason"]), subject_detail=detail)`.

- [ ] **Step 1: Write the failing test**

```python
import pytest

from app.api import query


@pytest.fixture
def sf_rows():
    return [{"id": "sf_orders", "name": "sf_orders", "source_type": "snowflake", "bucket": "S", "source_table": "T"}]


def test_sf_unregistered(sf_rows):
    detail = query._sf_path_refusal("s", "missing", rows=sf_rows, repo=None, is_admin=False, accessible_set=set())
    assert detail["reason"] == "sf_path_not_registered"


def test_sf_registered_not_granted(sf_rows, monkeypatch):
    monkeypatch.setattr(query, "_policied_row_over_physical_source", lambda *a, **k: None)
    detail = query._sf_path_refusal("S", "T", rows=sf_rows, repo=None, is_admin=False, accessible_set=set())
    assert detail["reason"] == "sf_path_access_denied"


def test_sf_registered_granted(sf_rows, monkeypatch):
    monkeypatch.setattr(query, "_policied_row_over_physical_source", lambda *a, **k: None)
    assert query._sf_path_refusal("S", "T", rows=sf_rows, repo=None, is_admin=False, accessible_set={"sf_orders"}) is None


def test_dispatch_unknown_remote_alias_refused_for_non_admin(monkeypatch):
    monkeypatch.setattr(query, "_caller_is_unrestricted_admin", lambda user, conn: False)
    check = query._source_path_refusal_for({"id": "u"}, None, [])
    refusal = check("other_remote", "s", "t")
    assert refusal is not None and refusal.status == 403
```

Before writing `_sf_path_refusal`, read the current `_sf_guardrail_inputs` and `_sf_row_for_path` and copy their per-path body exactly; the existing tests (`tests/test_snowflake_connector.py`, `tests/test_query_kbc_paths.py`, BQ path tests listed in Step 4) are the proof the extraction changed nothing.

- [ ] **Step 2: Run to verify failure**

Run: `.venv/bin/pytest tests/test_sql_gate_source_paths.py -q`
Expected: FAIL — `AttributeError: module 'app.api.query' has no attribute '_sf_path_refusal'`

- [ ] **Step 3: Extract**

Pattern, shown for Snowflake (repeat the same shape for kbc and the `BQ_PATH` branch of BigQuery):

```python
def _sf_path_refusal(schema_raw: str, table_raw: str, *, rows, repo, is_admin: bool, accessible_set) -> dict | None:
    row = _sf_row_for_path(rows, schema_raw, table_raw)
    if row is None:
        return {
            "reason": "sf_path_not_registered",
            "path": f"sf.{quote_ident(schema_raw)}.{quote_ident(table_raw)}",
            "hint": (
                "Direct Snowflake paths must point to a registered table. "
                "Register via `agnes admin register-table` or use the registered name from `agnes catalog`."
            ),
        }
    if is_admin:
        return None
    policied = _policied_row_over_physical_source(
        repo, source_type="snowflake", bucket=schema_raw, source_table=table_raw
    )
    if accessible_set is None or row["id"] not in accessible_set or _ungranted(policied, accessible_set):
        return {"reason": "sf_path_access_denied", "path": f"sf.{quote_ident(schema_raw)}.{quote_ident(table_raw)}"}
    if policied is not None:
        return {
            "reason": "sf_path_policied",
            "path": f"sf.{quote_ident(schema_raw)}.{quote_ident(table_raw)}",
            "registered_as": policied["name"],
            "hint": (
                "This Snowflake table carries an access policy, which is "
                f"enforced under its registered name. Query {policied['name']!r} "
                "instead of the direct sf.* path."
            ),
        }
    return None


def _sf_guardrail_inputs(sql: str, sql_lower: str, sys_conn, user, allowed) -> dict | None:
    from src.repositories import table_registry_repo

    repo = table_registry_repo()
    is_admin = _caller_is_unrestricted_admin(user, sys_conn)
    accessible_set = set(allowed) if allowed is not None else None
    rows = repo.list_by_source("snowflake")
    for m in SF_PATH.finditer(_mask_comments_for_path_scan(sql)):
        detail = _sf_path_refusal(
            m.group(1).strip('"'), m.group(2).strip('"'),
            rows=rows, repo=repo, is_admin=is_admin, accessible_set=accessible_set,
        )
        if detail is not None:
            return detail
    return None
```

Keep the existing docstring of `_sf_guardrail_inputs` (it is pre-existing text, not an added comment). Then:

```python
def _source_path_refusal_for(user, sys_conn, allowed):
    from src.repositories import table_registry_repo
    from src.sql_gate import Refusal
    from src.sql_gate.authorization import _EXTRACT_CATALOG_MESSAGE

    is_admin = _caller_is_unrestricted_admin(user, sys_conn)
    accessible_set = set(allowed) if allowed is not None else None
    repo = table_registry_repo()
    engines = {
        "sf": ("snowflake", _sf_path_refusal),
        "kbc": ("keboola", _kbc_path_refusal),
        "bq": ("bigquery", _bq_path_refusal),
    }

    def check(catalog: str, schema: str, name: str):
        engine = engines.get(catalog)
        if engine is None:
            if is_admin:
                return None
            return Refusal("sql_reference_not_allowed", 403, _EXTRACT_CATALOG_MESSAGE, subject=f"{catalog}.{schema}.{name}")
        source_type, refusal_fn = engine
        detail = refusal_fn(
            schema, name, rows=repo.list_by_source(source_type), repo=repo, is_admin=is_admin, accessible_set=accessible_set
        )
        if detail is None:
            return None
        return Refusal(detail["reason"], 403, str(detail.get("hint") or detail["reason"]), subject_detail=detail)

    return check
```

For `dbx`, add `"dbx": ("databricks", _dbx_path_refusal)` where `_dbx_path_refusal` wraps the per-path decision extracted from `connectors/databricks/remote.py::guardrail_inputs` in the same way (that function keeps calling the extracted piece). Use `rows=repo.list_by_source("databricks")`. Case: the gate passes lower-cased schema/name; the extracted functions already compare case-insensitively for registered rows (verify in `_sf_row_for_path` / kbc / bq row lookups; if one compares case-sensitively, lower-case both sides inside the extracted function and add a test).

- [ ] **Step 4: Run new + existing path tests**

Run: `.venv/bin/pytest tests/test_sql_gate_source_paths.py tests/test_snowflake_connector.py tests/test_query_kbc_paths.py tests/test_api_query_bq_raw_physical_path.py tests/test_bq_fqn_query_paths.py tests/test_api_query_guardrail.py -q -n 2`
Expected: PASS, no existing expectation changed.

- [ ] **Step 5: Commit**

```bash
git add app/api/query.py connectors/databricks/remote.py tests/test_sql_gate_source_paths.py
git commit -m "refactor(query): one per-path access decision per engine"
```

---

### Task 7: Wire the gate into every local entry point

**Files:**
- Modify: `app/api/query.py` (`run_catalog_query`, `run_remote_select_to_arrow`; new `_gate_principal`, `_run_sql_gate`)
- Modify: `src/remote_query.py` (`RemoteQueryEngine.execute`)
- Test: `tests/test_sql_gate_endpoints.py`

**Interfaces:**
- Consumes: `check_sql`, `GatePrincipal`, `CatalogView`, `refusal_to_http` (Task 5); `_source_path_refusal_for` (Task 6).
- Produces:
  - `_gate_principal(user, sys_conn, allowed) -> GatePrincipal`.
  - `_run_sql_gate(sql: str, *, analytics, user, sys_conn, allowed) -> ParsedSql` — raises the mapped `HTTPException` on refusal.

- [ ] **Step 1: Write the failing endpoint tests**

Use the existing seeded fixtures (`seeded_app`, its analyst and admin tokens, and the helpers the current guard tests use to register a table and grant it — copy the setup from `tests/test_query_file_table_functions_guard.py`).

```python
import pytest

HIDDEN = [
    "SELECT * FROM 'x.parquet'",
    "SELECT * FROM read_csv('x.csv')",
    "SELECT * FROM glob('*')",
    "SELECT getenv('HOME')",
    "SELECT * FROM information_schema.tables",
    "SHOW TABLES",
    "PIVOT orders ON a USING sum(a)",
    "SELECT * FROM secret_view",
    'SELECT * FROM "SECRET_VIEW"',
    "WITH x AS (SELECT * FROM secret_view), secret_view AS (SELECT 1) SELECT * FROM x",
]


@pytest.mark.parametrize("sql", HIDDEN)
def test_refused_through_api_query(analyst_client, sql):
    response = analyst_client.post("/api/query", json={"sql": sql})
    assert response.status_code in (400, 403, 413), response.text


def test_granted_view_runs(analyst_client):
    response = analyst_client.post("/api/query", json={"sql": "SELECT count(*) FROM granted_view"})
    assert response.status_code == 200, response.text


def test_over_inspection_limit_is_413(analyst_client, monkeypatch):
    monkeypatch.setattr("src.sql_length.max_inspected_sql_bytes", lambda: 64)
    response = analyst_client.post("/api/query", json={"sql": "SELECT " + ", ".join(["1"] * 40)})
    assert response.status_code == 413
    assert response.json()["detail"]["error"] == "sql_too_long_to_inspect"


def test_scan_from_query_is_gated(analyst_client):
    response = analyst_client.post("/api/v2/scan", json={"from_query": "SELECT * FROM 'x.parquet'"})
    assert response.status_code in (400, 403)


def test_admin_reads_extract_catalog(admin_client, extract_catalog_name):
    response = admin_client.post("/api/query", json={"sql": f"SELECT count(*) FROM {extract_catalog_name}.main.granted_table"})
    assert response.status_code == 200, response.text


def test_hybrid_refuses_file_source(admin_client):
    response = admin_client.post("/api/query/hybrid", json={"sql": "SELECT * FROM 'x.parquet'", "register_bq": {}})
    assert response.status_code in (400, 403)
```

Name fixtures to match what the copied setup provides; if a fixture with that role does not exist, define it in this file from the copied setup.

- [ ] **Step 2: Run to verify failure**

Run: `.venv/bin/pytest tests/test_sql_gate_endpoints.py -q -n 2`
Expected: at least `test_over_inspection_limit_is_413`, `test_hybrid_refuses_file_source` and `test_admin_reads_extract_catalog` FAIL (the last only if the current layers already pass it; record which).

- [ ] **Step 3: Implement in `app/api/query.py`**

```python
def _gate_principal(user, sys_conn, allowed):
    from connectors.internal.access import is_internal_table
    from src.sql_gate import GatePrincipal

    registry_rows = table_registry_repo().list_all()
    is_admin = allowed is None
    allowed_ids = set(allowed or ())
    readable = frozenset(
        view_name_for_registry_row(r).lower()
        for r in registry_rows
        if r.get("name") and (is_admin or r.get("id") in allowed_ids) and not is_internal_table(r.get("id") or "")
    )

    def internal_readable(name: str) -> bool:
        if isinstance(user, PRINCIPAL_TYPES):
            return False
        try:
            require_table_access(user, name, sys_conn)
        except HTTPException:
            return False
        return True

    return GatePrincipal(
        is_admin=is_admin,
        readable_views=readable,
        internal_readable=internal_readable,
        source_path_refusal=_source_path_refusal_for(user, sys_conn, allowed),
    ), registry_rows


def _run_sql_gate(sql: str, *, analytics, user, sys_conn, allowed):
    from connectors.internal.access import internal_table_ids
    from src.sql_gate import CatalogView, Refusal, check_sql, refusal_to_http

    principal, registry_rows = _gate_principal(user, sys_conn, allowed)
    extra = [view_name_for_registry_row(r) for r in registry_rows if r.get("name") or r.get("id")]
    view = CatalogView.from_connection(analytics, extra_default_names=[*extra, *internal_table_ids()])
    result = check_sql(sql, view=view, principal=principal)
    if isinstance(result, Refusal):
        raise refusal_to_http(result)
    return result
```

If `connectors.internal.access` has no `internal_table_ids()`, add it there returning the ids `is_internal_table` recognises (read that module first; reuse its existing constant).

Call sites:

1. `run_catalog_query`: the internal short-circuit runs before the analytics connection is opened. Move `allowed = get_accessible_tables(user, conn)` and `analytics = get_analytics_db_readonly()` above the `find_internal_refs` block, and insert directly after `_assert_sql_within_length_cap(sql)`:

```python
    allowed = get_accessible_tables(user, conn)
    analytics = get_analytics_db_readonly()
    _run_sql_gate(sql, analytics=analytics, user=user, sys_conn=conn, allowed=allowed)
```

Keep every later use of `allowed`/`analytics` reading these variables (delete the later duplicate assignments). If `get_analytics_db_readonly()` returns a connection the internal branch must not hold, close it there exactly as the non-internal path closes it (read the `finally:` at the end of `run_catalog_query`).

2. `run_remote_select_to_arrow`: same three lines directly after `_assert_sql_within_length_cap(sql)`, and remove the later duplicate `allowed`/`analytics` assignments.

3. `src/remote_query.py` `RemoteQueryEngine.execute`: hybrid is admin-only (`require_admin`), so the principal is admin:

```python
    def execute(self, sql: str) -> Dict[str, Any]:
        from src.sql_gate import CatalogView, GatePrincipal, Refusal, check_sql

        principal = GatePrincipal(
            is_admin=True,
            readable_views=frozenset(),
            internal_readable=lambda name: False,
            source_path_refusal=lambda catalog, schema, name: None,
        )
        view = CatalogView.from_connection(self._conn, extra_default_names=self._registered_aliases())
        result = check_sql(sql, view=view, principal=principal)
        if isinstance(result, Refusal):
            raise RemoteQueryError(result.message, error_type="query_error", details={"error": result.code})
        _validate_sql(sql)
```

`_registered_aliases()` returns the alias names the engine registered for its BQ sub-queries in phase 1 (read `RemoteQueryEngine` to find where they are stored; they are views/tables on `self._conn`, so if they appear in `information_schema.tables` the snapshot fallback already lists them — then pass `[]`).

- [ ] **Step 4: Run endpoint tests + existing guard suites**

Run: `.venv/bin/pytest tests/test_sql_gate_endpoints.py tests/test_query_guard_table_sources.py tests/test_query_file_table_functions_guard.py tests/test_query_from_string_literal_guard.py tests/test_sql_string_table_functions_guard.py tests/test_query_bigquery_extension_functions.py tests/test_api_query_rbac_cross_source_collision.py tests/test_query_hybrid*.py -q -n 2`
Expected: PASS. Where an existing test pins a status or detail the gate now answers differently, change that expectation only if the case is in the "Decisions made while planning" list, and list every such change in the PR description.

- [ ] **Step 5: Commit**

```bash
git add app/api/query.py src/remote_query.py connectors/internal/access.py tests/test_sql_gate_endpoints.py
git commit -m "feat(sql-gate): run the gate first on every local query path"
```

---

### Task 8: Retire the replaced readers; disagreement log for the rest

**Files:**
- Modify: `app/api/query.py`
- Test: `tests/test_sql_gate_disagreement.py`

**Interfaces:**
- Consumes: `ParsedSql` returned by `_run_sql_gate` (Task 7).
- Produces: `_extra_deny(layer: str, sql: str, check: Callable[[], None]) -> None` — runs `check`; on `HTTPException` logs `sql_gate_disagreement` (structured: `layer`, `sql_sha256` first 16 hex chars, `status`) at WARNING and re-raises.

- [ ] **Step 1: Write the failing test**

```python
import logging

import pytest
from fastapi import HTTPException

from app.api import query


def test_extra_deny_logs_and_reraises(caplog):
    def refuse():
        raise HTTPException(status_code=400, detail="nope")

    with caplog.at_level(logging.WARNING), pytest.raises(HTTPException):
        query._extra_deny("blocklist", "SELECT 1", refuse)
    record = next(r for r in caplog.records if "sql_gate_disagreement" in r.getMessage())
    assert "blocklist" in record.getMessage() and "SELECT 1" not in record.getMessage()


def test_extra_deny_silent_when_allowed(caplog):
    with caplog.at_level(logging.WARNING):
        query._extra_deny("blocklist", "SELECT 1", lambda: None)
    assert not [r for r in caplog.records if "sql_gate_disagreement" in r.getMessage()]


def test_text_fallback_is_gone():
    for name in ("_sql_text_references_name", "_sql_referenced_names", "_sql_referenced_names_unguarded", "_oracle_answers_as_expected", "_sql_qualified_references", "_FUNCTION_CALL_FALLBACK_RE", "_MAX_ORACLE_SQL_CHARS"):
        assert not hasattr(query, name), name
```

- [ ] **Step 2: Run to verify failure**

Run: `.venv/bin/pytest tests/test_sql_gate_disagreement.py -q`
Expected: FAIL — `_extra_deny` missing, old names present.

- [ ] **Step 3: Implement**

```python
def _extra_deny(layer: str, sql: str, check) -> None:
    try:
        check()
    except HTTPException as exc:
        digest = hashlib.sha256(sql.encode("utf-8", "surrogatepass")).hexdigest()[:16]
        logger.warning("sql_gate_disagreement layer=%s sql_sha256=%s status=%s", layer, digest, exc.status_code)
        raise
```

(`hashlib` import at module top if missing.)

Replacements, in this order, running `tests/sql_gate` and the Task 7 suite after each:

1. `_sql_reference_test(sql_lower)` → make it take the `ParsedSql` from the gate: `references = {r.name for r in parsed.relations}.__contains__`. Thread `parsed` from `_run_sql_gate` into `_enforce_non_admin_sql_rbac(analytics, sql_lower, allowed, parsed)` and into the internal-branch registry check. Delete `_sql_referenced_names`, `_sql_referenced_names_unguarded`, `_oracle_answers_as_expected`, `_warn_probe_failure` and its globals, `_MAX_ORACLE_SQL_CHARS`, `_sql_text_references_name`, `_mask_backticks`-only uses that served the fallback.
2. `_sql_qualified_references` (artifacts) → replace its caller's use with `[(r.catalog, r.schema, r.name) for r in parsed.relations]` taken from `check_sql`/`parse_sql` (the artifact path runs through `run_catalog_query`, so read the caller first and pass the parsed result in, or call `parse_sql(sql, max_bytes=max_inspected_sql_bytes())` there and treat a `Refusal` as "refuse").
3. `_refused_function_call` / `_sql_called_function_names*` / `_FUNCTION_CALL_FALLBACK_RE` / the function oracle globals → delete; the gate's function allowlist replaces them. `src/remote_query._validate_sql` imports `_refused_function_call`: remove that block (the gate runs first in `execute`). Keep `_REFUSED_FUNCTIONS`, `_REFUSED_FUNCTION_PREFIXES`, `_REFUSED_FUNCTION_SUFFIXES` (Task 3's test reads them; they document the seed of the denylist).
4. Wrap the remaining layers in `_extra_deny` at their call sites in `run_catalog_query` and `run_remote_select_to_arrow`:
   - `_extra_deny("select_only", sql_lower, lambda: _assert_select_only(sql_lower))`
   - inside `_enforce_non_admin_sql_rbac`: `_extra_deny("catalog_ref", sql_lower, lambda: _assert_no_ungranted_catalog_ref(sql_lower_masked, analytics))` and the view/internal-metadata loops each wrapped as `"view_names"` / `"extract_metadata"`
   - `_refuse_materialized_bigquery_reference` → `"materialized_bq"`
   - `_sf_guardrail_inputs` / `_kbc_guardrail_inputs` raise sites → `"sf_paths"` / `"kbc_paths"` (wrap the `raise HTTPException(...)` in a local function and pass it).
   Do not wrap the BigQuery/Databricks push-down guards (out of scope; they have their own reading).

- [ ] **Step 4: Run**

Run: `.venv/bin/pytest tests/test_sql_gate_disagreement.py tests/sql_gate tests/test_sql_gate_endpoints.py tests/test_query_guard_table_sources.py tests/test_query_blocklist_literal_masking.py tests/test_query_leading_comment_guard.py tests/test_query_semicolon_in_comment.py tests/test_query_scanner_matches_duckdb_lexer.py tests/test_strip_sql_noise_is_linear.py tests/test_query_sql_length_cap.py tests/artifacts -q -n 2`
Expected: PASS. Tests that imported a deleted helper directly (`grep -rln "_sql_referenced_names\|_sql_text_references_name\|_refused_function_call\|_sql_qualified_references" tests/`) are rewritten against `src.sql_gate` with the same inputs and the same refused/allowed verdicts; list each rewritten file in the PR description.

- [ ] **Step 5: Commit**

```bash
git add app/api/query.py src/remote_query.py src/artifacts tests/test_sql_gate_disagreement.py
git commit -m "refactor(query): gate is the reader; old layers deny extra and log disagreement"
```

(Add every rewritten test file by path.)

---

### Task 9: Access-policy bodies refuse foreign-qualified tables

**Files:**
- Modify: `src/access_policy_validate.py` (`_reject_bad_table_references`)
- Test: `tests/test_access_policy_qualified_refs.py`

**Interfaces:**
- Produces: new refusal code `policy_qualified_table_reference` (`PolicyValidationError`).

- [ ] **Step 1: Write the failing test**

Copy the validator invocation from an existing policy-validation test (`grep -rln "policy_unlisted_table_reference" tests/`) and parametrize:

```python
import pytest

from src.access_policy_validate import PolicyValidationError

CASES_REFUSED = [
    "SELECT * FROM other_catalog.main.orders",
    "SELECT * FROM other_schema.orders",
    "SELECT * FROM jira.main.mapping_t",
]
CASES_ALLOWED = [
    "SELECT * FROM orders WHERE region = $user_email",
    "SELECT * FROM main.orders WHERE region = $user_email",
]


@pytest.mark.parametrize("body", CASES_REFUSED)
def test_qualified_refused(validate_body, body):
    with pytest.raises(PolicyValidationError) as info:
        validate_body(body, table_name="orders", mapping_table_names={"mapping_t"})
    assert info.value.code == "policy_qualified_table_reference"


@pytest.mark.parametrize("body", CASES_ALLOWED)
def test_unqualified_or_main_allowed(validate_body, body):
    validate_body(body, table_name="orders", mapping_table_names={"mapping_t"})
```

`validate_body` is a fixture defined in this file that calls the public validator the existing tests call, with the same dialect they use.

- [ ] **Step 2: Run to verify failure**

Run: `.venv/bin/pytest tests/test_access_policy_qualified_refs.py -q`
Expected: FAIL on `CASES_REFUSED`.

- [ ] **Step 3: Implement** — in the `for table in statement.find_all(exp.Table):` loop of `_reject_bad_table_references`, before the name check:

```python
        catalog = (table.catalog or "").lower()
        schema = (table.db or "").lower()
        if catalog or schema not in ("", "main"):
            raise PolicyValidationError(
                "policy_qualified_table_reference",
                f"policy references {table.sql()!r} with a catalog or schema; reference this table and "
                "mapping tables by their unqualified registered names",
            )
```

- [ ] **Step 4: Run new + existing policy tests**

Run: `.venv/bin/pytest tests/test_access_policy_qualified_refs.py tests/test_access_policy*.py tests/test_table_access_polic*.py -q -n 2`
Expected: PASS. A pre-existing test that uses a qualified name for a legitimate policy is a real conflict: stop and report it rather than loosening the rule.

- [ ] **Step 5: Commit**

```bash
git add src/access_policy_validate.py tests/test_access_policy_qualified_refs.py
git commit -m "fix(policy): refuse catalog- or schema-qualified tables in a policy body"
```

---

### Task 10: Bypass corpus through the gate alone, performance bound

**Files:**
- Modify: `tests/test_sql_gate_endpoints.py`
- Test: same file

**Interfaces:**
- Consumes: `_extra_deny` (Task 8) — patched to a no-op to prove the gate is primary.

- [ ] **Step 1: Write the tests**

```python
import time

import pytest

from src.sql_gate import Refusal, check_sql
from src.sql_gate.parse import parse_sql


def _corpus():
    from tests import test_query_blocklist_literal_masking as masking

    payloads = list(getattr(masking, "HIDDEN_REFERENCE_PAYLOADS", []))
    payloads += [
        "SELECT * FROM 'x.parquet'",
        "SELECT * FROM read_parquet('x')",
        "SELECT * FROM glob('*')",
        "SELECT $$x$$, * FROM secret_view",
        "SELECT * FROM `secret_view`",
        "SELECT * FROM secret​_view",
        "SELECT E'a'\n'b', * FROM secret_view",
        "SELECT * FROM glob ('*')",
        "SELECT * FROM bigquery_scan('p.d.t')",
        "SELECT * FROM query_table('secret_view')",
        "SELECT json_execute_serialized_sql('')",
    ]
    return payloads


@pytest.mark.parametrize("sql", _corpus())
def test_gate_alone_refuses_every_known_bypass(analyst_client, monkeypatch, sql):
    monkeypatch.setattr("app.api.query._extra_deny", lambda layer, sql, check: None)
    response = analyst_client.post("/api/query", json={"sql": sql})
    assert response.status_code in (400, 403, 413), (sql, response.status_code, response.text)


def test_inspection_time_scales_linearly():
    small = "SELECT " + ", ".join(f"c{i} + 1" for i in range(500)) + " FROM t"
    large = "SELECT " + ", ".join(f"c{i} + 1" for i in range(8000)) + " FROM t"
    def best(sql):
        runs = []
        for _ in range(3):
            start = time.perf_counter()
            parse_sql(sql, max_bytes=1 << 20)
            runs.append(time.perf_counter() - start)
        return min(runs)
    ratio = best(large) / best(small)
    assert ratio < 16 * 3, ratio


def test_256_kib_statement_inspects_within_budget():
    sql = "SELECT " + ", ".join(f"c{i} + 1" for i in range(23000)) + " FROM t"
    assert len(sql) <= 256 * 1024
    start = time.perf_counter()
    assert not isinstance(parse_sql(sql, max_bytes=256 * 1024), Refusal)
    assert time.perf_counter() - start < 2.0
```

`secret_view` is the ungranted view the endpoint fixtures create (Task 7); if `HIDDEN_REFERENCE_PAYLOADS` lives in another module, import it from there (`grep -rn "HIDDEN_REFERENCE_PAYLOADS =" tests/`).

- [ ] **Step 2: Run**

Run: `.venv/bin/pytest tests/test_sql_gate_endpoints.py -q -n 2`
Expected: PASS. Any payload that returns 200 with the extra layers off is a gate gap: fix it in `src/sql_gate`, add the payload to `tests/sql_gate/test_parse.py` or `test_authorize.py` as a unit case, and re-run.

- [ ] **Step 3: Commit**

```bash
git add tests/test_sql_gate_endpoints.py
git commit -m "test(sql-gate): every known bypass is refused by the gate alone"
```

---

### Task 11: Docs, changelog, replay script

**Files:**
- Create: `changelog.d/sql-reference-gate.md`
- Modify: `docs/api-reference.md` (the `/api/query` errors section next to `sql_too_long`)
- Create: `scripts/dev/sql_gate_replay.py`
- Test: `tests/test_changelog_integrity.py`, `scripts/verify_syncmap.py`

- [ ] **Step 1: Changelog fragment**

```markdown
### Changed

- **BREAKING** `/api/query`, `/api/query/hybrid`, `/api/v2/scan` (`from_query`) and artifact live data now decide access from DuckDB's own parse of the statement before anything else runs. Three kinds of statement that used to run are now refused: `PIVOT`/`UNPIVOT` statements (`400 sql_not_inspectable`, rewrite with `CASE WHEN` and `GROUP BY`), statements longer than `query.max_inspected_sql_bytes` (default 256 KiB, `413 sql_too_long_to_inspect`), and calls to DuckDB functions that are not on the instance's function allowlist (`400 sql_function_not_allowed`). A table name that does not exist now answers like a table outside your stack.

### Added

- `query.max_inspected_sql_bytes` in `/admin/server-config`: the largest statement checked against access rules by parsing it.

### Fixed

- An access-policy body may no longer reference a table with a catalog or schema other than `main` (`policy_qualified_table_reference`).
- `/api/query/hybrid` now refuses literal file paths in `FROM`, like `/api/query`.
```

- [ ] **Step 2: API reference** — add, after the `sql_too_long` paragraph:

```markdown
Before a statement runs, Agnes parses it with DuckDB and checks every table and function it uses. Refusals:

| Status | `error` | Meaning |
|---|---|---|
| 400 | `sql_not_parseable` | DuckDB cannot parse the statement; `message` carries DuckDB's error. |
| 400 | `sql_not_inspectable` | The statement cannot be checked (a `PIVOT`/`UNPIVOT` statement); rewrite it with `CASE WHEN` and `GROUP BY`. |
| 400 | `sql_not_select`, `sql_multi_statement` | Not a single read-only `SELECT`. |
| 413 | `sql_too_long_to_inspect` | Longer than `query.max_inspected_sql_bytes` (default 256 KiB). |
| 400 | `sql_function_not_allowed` | `function` is not on the allowlist. |
| 400 | `sql_file_reference` | A file or path used as a table. |
| 400 | `sql_reference_not_found` | (admins) the table does not exist. |

A table outside your stack, or one that does not exist, answers `403` with the same text as before.
```

- [ ] **Step 3: Replay script** (`scripts/dev/sql_gate_replay.py`) — run on a dev instance by an operator, not in CI:

```python
from __future__ import annotations

import collections
import json
import sys

from src.sql_gate.parse import ParsedSql, Refusal, parse_sql


def main(path: str) -> None:
    counts: collections.Counter[str] = collections.Counter()
    for line in open(path, encoding="utf-8"):
        preview = (json.loads(line).get("params") or {}).get("sql_preview") or ""
        if len(preview) >= 200:
            counts["not_replayable_truncated"] += 1
            continue
        result = parse_sql(preview, max_bytes=256 * 1024)
        counts["parsed" if isinstance(result, ParsedSql) else result.code] += 1
    for key, value in counts.most_common():
        print(f"{value:8d}  {key}")


if __name__ == "__main__":
    main(sys.argv[1])
```

Input: one JSON audit row per line for actions `query.local` and `query.remote` (export with the instance's audit export; the operator chooses the window). It counts parse-level refusals only; relation and function refusals need the instance's grants and are measured by the disagreement log after deploy.

- [ ] **Step 4: Run guards**

Run: `.venv/bin/python scripts/verify_syncmap.py && .venv/bin/pytest tests/test_changelog_integrity.py tests/test_document_links.py -q`
Expected: PASS. If the sync-map names further surfaces for a new error code (CLI hints in `cli/query_hints.py`, MCP tool docs), add the hint for `sql_not_inspectable` and `sql_function_not_allowed` there with a test in the matching test file.

- [ ] **Step 5: Commit**

```bash
git add changelog.d/sql-reference-gate.md docs/api-reference.md scripts/dev/sql_gate_replay.py
git commit -m "docs(sql-gate): error codes, changelog, replay script"
```

---

## After the last task

- Open the PR as **draft** (`gh pr create --draft`), body: the spec link, the "Decisions made while planning" list, every changed test expectation, the replay counts (filled after Task 11's script runs on a dev instance), and the disagreement-log plan.
- Watch CI (`gh pr checks <n> --watch`); fix from CI logs.
- Show the user the PR before it goes ready.
