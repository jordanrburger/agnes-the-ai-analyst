from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import dataclass
from typing import Any, Literal

import duckdb

from src.duckdb_conn import _open_duckdb

_PIVOT_MESSAGE = (
    "PIVOT and UNPIVOT statements cannot be checked against your access rules, so they are refused. "
    "Rewrite the PIVOT as an aggregate with CASE WHEN per column and GROUP BY, "
    "for example SUM(CASE WHEN b = 1 THEN a END) AS b_1 ... GROUP BY <keys>."
)
_NOT_SELECT_MESSAGE = "Only read-only SELECT/WITH statements are allowed; query registered views by name instead."
_MULTI_STATEMENT_MESSAGE = "Only single SELECT queries are allowed; this statement contains more than one."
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


logger = logging.getLogger(__name__)
_SERIALIZE_WARNING_INTERVAL_SECONDS = 60.0
_last_serialize_warning: float | None = None
_WARNING_LOCK = threading.Lock()
_monotonic = time.monotonic
_CONN: duckdb.DuckDBPyConnection | None = None
_CONN_LOCK = threading.Lock()


def _warn_serialize_failure(exc: Exception) -> None:
    global _last_serialize_warning
    now = _monotonic()
    with _WARNING_LOCK:
        if _last_serialize_warning is not None and now - _last_serialize_warning < _SERIALIZE_WARNING_INTERVAL_SECONDS:
            return
        _last_serialize_warning = now
    logger.warning("sql gate: parsing a statement failed; the statement was refused", exc_info=exc)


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
            raw = tuple(str(node.get(key) or "") for key in ("catalog_name", "schema_name", "table_name"))
            catalog, schema, name = (part.lower() for part in raw)
            if not (not catalog and not schema and name in visible):
                relations.append(RelationRef(catalog, schema, name, _written(*raw)))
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
    except Exception as exc:  # noqa: BLE001
        _warn_serialize_failure(exc)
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
    except Exception:  # noqa: BLE001
        return Refusal("sql_not_inspectable", 400, _UNINSPECTABLE_MESSAGE)
