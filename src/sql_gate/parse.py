from __future__ import annotations

import contextvars
import json
import functools
import logging
import re
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Literal

import duckdb

from src.duckdb_conn import _open_duckdb
from src.sql_ident import quote_ident

_PIVOT_MESSAGE = (
    "PIVOT and UNPIVOT statements cannot be checked against your access rules, so they are refused. "
    "Rewrite the PIVOT as an aggregate with CASE WHEN per column and GROUP BY, "
    "for example SUM(CASE WHEN b = 1 THEN a END) AS b_1 ... GROUP BY <keys>."
)
_NOT_SELECT_MESSAGE = "Only read-only SELECT/WITH statements are allowed; query registered views by name instead."
_EMPTY_MESSAGE = "The statement is empty. Enter a SELECT statement."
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
    catalog_listing: bool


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


_BROKEN_CONNECTION_ERRORS = (duckdb.FatalException, duckdb.InternalException, duckdb.ConnectionException)


def _discard_connection(broken: duckdb.DuckDBPyConnection) -> None:
    global _CONN
    with _CONN_LOCK:
        if _CONN is broken:
            _CONN = None
    try:
        broken.close()
    except duckdb.Error:
        pass


def _serialize_on(conn: duckdb.DuckDBPyConnection, sql: str) -> dict[str, Any]:
    cursor = conn.cursor()
    try:
        row = cursor.execute("SELECT json_serialize_sql(?)", [sql]).fetchone()
    finally:
        cursor.close()
    return json.loads(row[0])


def _serialize(sql: str) -> dict[str, Any]:
    conn = _connection()
    try:
        return _serialize_on(conn, sql)
    except _BROKEN_CONNECTION_ERRORS as exc:
        _warn_serialize_failure(exc)
        _discard_connection(conn)
    return _serialize_on(_connection(), sql)


def _first_keyword(sql: str) -> str:
    for start, kind in duckdb.tokenize(sql):
        if kind == duckdb.token_type.comment:
            continue
        end = start
        while end < len(sql) and (sql[end].isalnum() or sql[end] == "_"):
            end += 1
        return sql[start:end].lower()
    return ""


_SYNTAX_ERROR_RE = re.compile(r'syntax error at or near "([^"]+)"')
_MAX_KEYWORD_ALIASES = 16
_KEYWORDS: frozenset[str] | None = None


def _keywords() -> frozenset[str]:
    global _KEYWORDS
    if _KEYWORDS is None:
        cursor = _connection().cursor()
        try:
            rows = cursor.execute("SELECT keyword_name FROM duckdb_keywords()").fetchall()
        finally:
            cursor.close()
        _KEYWORDS = frozenset(row[0] for row in rows)
    return _KEYWORDS


_RESERVED_KEYWORDS: frozenset[str] | None = None


def reserved_keywords() -> frozenset[str]:
    global _RESERVED_KEYWORDS
    if _RESERVED_KEYWORDS is None:
        cursor = _connection().cursor()
        try:
            rows = cursor.execute(
                "SELECT keyword_name FROM duckdb_keywords() WHERE keyword_category = 'reserved'"
            ).fetchall()
        finally:
            cursor.close()
        _RESERVED_KEYWORDS = frozenset(str(row[0]).lower() for row in rows)
    return _RESERVED_KEYWORDS


def _keyword_aliases(sql: str, document: dict[str, Any]) -> list[str]:
    aliases: list[str] = []
    for _ in range(_MAX_KEYWORD_ALIASES):
        match = _SYNTAX_ERROR_RE.fullmatch(str(document.get("error_message") or ""))
        position = str(document.get("position") or "")
        if not match or not position.isdigit():
            return []
        word, start = match.group(1), int(position)
        if word.lower() not in _keywords() or sql[start : start + len(word)] != word:
            return []
        aliases.append(word)
        sql = f"{sql[:start]}AS {sql[start:]}"
        try:
            document = _serialize(sql)
        except duckdb.Error:
            return []
        if not document.get("error"):
            return aliases
    return []


def _keyword_alias_message(error_message: str, aliases: list[str]) -> str:
    quoted = ", ".join(quote_ident(alias) for alias in aliases)
    verb = "is a DuckDB keyword" if len(aliases) == 1 else "are DuckDB keywords"
    return (
        f"{error_message}. {quoted} {verb}: as an alias, a keyword needs AS before it or double quotes, "
        f"for example AS {aliases[0]} or {quote_ident(aliases[0])}."
    )


def _classify_unserializable(sql: str, document: dict[str, Any]) -> Refusal:
    error_message = str(document.get("error_message") or "")
    if "Only SELECT statements" not in error_message:
        aliases = _keyword_aliases(sql, document)
        message = _keyword_alias_message(error_message, aliases) if aliases else error_message
        return Refusal("sql_not_parseable", 400, message)
    if _first_keyword(sql) in {"pivot", "unpivot", "pivot_wider", "pivot_longer"}:
        return Refusal("sql_not_inspectable", 400, _PIVOT_MESSAGE)
    cursor = _connection().cursor()
    try:
        statements = cursor.extract_statements(sql)
    except duckdb.Error as exc:
        return Refusal("sql_not_parseable", 400, str(exc))
    finally:
        cursor.close()
    if len(statements) > 1:
        return Refusal("sql_multi_statement", 400, _MULTI_STATEMENT_MESSAGE)
    return Refusal("sql_not_select", 400, _NOT_SELECT_MESSAGE)


def _cte_entries(node: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    cte_map = node.get("cte_map")
    if not isinstance(cte_map, dict):
        return []
    entries = []
    for item in cte_map.get("map") or []:
        name = str(item.get("key") or "").lower()
        query = (item.get("value") or {}).get("query") or {}
        entries.append((name, query))
    return entries


def _written(catalog: str, schema: str, name: str) -> str:
    return ".".join(part for part in (catalog, schema, name) if part)


def _walk(document: dict[str, Any]) -> ParsedSql:
    relations: list[RelationRef] = []
    functions: list[FunctionRef] = []
    catalog_listing = False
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
            for name, query in entries:
                stack.append((query, visible | frozenset(earlier), False))
                earlier.add(name)
            visible = visible | frozenset(earlier)
        node_type = node.get("type")
        if node_type == "BASE_TABLE":
            raw = tuple(str(node.get(key) or "") for key in ("catalog_name", "schema_name", "table_name"))
            catalog, schema, name = (part.lower() for part in raw)
            if not (not catalog and not schema and name in visible):
                relations.append(RelationRef(catalog, schema, name, _written(*raw)))
        elif node_type == "SHOW_REF" and node.get("query") is None:
            catalog_listing = True
        name = node.get("function_name")
        if isinstance(name, str) and name:
            functions.append(FunctionRef(name.lower(), "table" if in_table_function else "scalar"))
        recursive_name = str(node.get("cte_name") or "").lower() if node_type == "RECURSIVE_CTE_NODE" else ""
        for key, value in node.items():
            if key == "cte_map":
                continue
            scope = visible | {recursive_name} if recursive_name and key == "right" else visible
            stack.append((value, scope, node_type == "TABLE_FUNCTION" and key == "function"))
    return ParsedSql(tuple(relations), tuple(functions), catalog_listing)


class _SerializeFailed(Exception):
    pass


@dataclass(frozen=True)
class _Inspection:
    parsed: ParsedSql | Refusal
    base_table_names: frozenset[str] | None


_inspections: contextvars.ContextVar[dict[str, _Inspection] | None] = contextvars.ContextVar(
    "sql_inspections", default=None
)


_INSPECTED_MAX_ENTRIES = 512
_INSPECTED_MAX_SQL_BYTES = 16384


class _NotRemembered(Exception):
    def __init__(self, inspection: _Inspection) -> None:
        super().__init__()
        self.inspection = inspection


def _cacheable_text(sql: str) -> bool:
    return (
        len(sql) <= _INSPECTED_MAX_SQL_BYTES and len(sql.encode("utf-8", "surrogatepass")) <= _INSPECTED_MAX_SQL_BYTES
    )


def _inspect_uncached(sql: str) -> _Inspection:
    try:
        document = _serialize(sql)
    except Exception as exc:
        _warn_serialize_failure(exc)
        raise _SerializeFailed from exc
    return _Inspection(_parsed(sql, document), _base_table_names(document))


@functools.lru_cache(maxsize=_INSPECTED_MAX_ENTRIES)
def _inspect_remembered(sql: str) -> _Inspection:
    inspection = _inspect_uncached(sql)
    if not isinstance(inspection.parsed, ParsedSql):
        raise _NotRemembered(inspection)
    return inspection


@contextmanager
def inspection_scope() -> Iterator[None]:
    token = _inspections.set({})
    try:
        yield
    finally:
        _inspections.reset(token)


def _inspect(sql: str) -> _Inspection:
    memo = _inspections.get()
    if memo is not None and sql in memo:
        return memo[sql]
    if _cacheable_text(sql):
        try:
            inspection = _inspect_remembered(sql)
        except _NotRemembered as refused:
            inspection = refused.inspection
    else:
        inspection = _inspect_uncached(sql)
    if memo is not None:
        memo[sql] = inspection
    return inspection


def _base_table_names(document: Any) -> frozenset[str] | None:
    if not isinstance(document, dict) or document.get("error") or not document.get("statements"):
        return None
    names: set[str] = set()
    stack: list[Any] = [document.get("statements")]
    while stack:
        node = stack.pop()
        if isinstance(node, list):
            stack.extend(node)
        elif isinstance(node, dict):
            if node.get("type") == "BASE_TABLE":
                name = str(node.get("table_name") or "").lower()
                if name:
                    names.add(name)
            stack.extend(node.values())
    return frozenset(names)


def _parsed(sql: str, document: Any) -> ParsedSql | Refusal:
    if not isinstance(document, dict):
        return Refusal("sql_not_inspectable", 400, _UNINSPECTABLE_MESSAGE)
    if document.get("error"):
        return _classify_unserializable(sql, document)
    statements = document.get("statements")
    if not isinstance(statements, list):
        return Refusal("sql_not_inspectable", 400, _UNINSPECTABLE_MESSAGE)
    if not statements:
        return Refusal("sql_empty", 400, _EMPTY_MESSAGE)
    if len(statements) > 1:
        return Refusal("sql_multi_statement", 400, _MULTI_STATEMENT_MESSAGE)
    try:
        return _walk(document)
    except Exception:  # noqa: BLE001
        return Refusal("sql_not_inspectable", 400, _UNINSPECTABLE_MESSAGE)


def all_base_table_names(sql: str, *, max_bytes: int) -> set[str] | None:
    if len(sql.encode("utf-8", "surrogatepass")) > max_bytes:
        return None
    try:
        names = _inspect(sql).base_table_names
    except _SerializeFailed:
        return None
    return None if names is None else set(names)


def parse_sql(sql: str, *, max_bytes: int) -> ParsedSql | Refusal:
    if len(sql.encode("utf-8", "surrogatepass")) > max_bytes:
        return Refusal(
            "sql_too_long_to_inspect",
            413,
            f"Refused: the statement is longer than this instance inspects ({max_bytes} bytes, "
            "query.max_inspected_sql_bytes). Split it into smaller queries or ask an admin to raise the limit.",
        )
    try:
        return _inspect(sql).parsed
    except _SerializeFailed:
        return Refusal("sql_not_inspectable", 400, _UNINSPECTABLE_MESSAGE)
