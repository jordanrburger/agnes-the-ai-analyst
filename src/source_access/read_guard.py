from __future__ import annotations

import contextlib
import json
import re
import threading
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any, Self

import duckdb

from src.source_access.refusals import SourceAccessRefusal

PASSTHROUGH_READ_HINT = (
    "This BigQuery table reads as each person (passthrough), so Agnes does not serve it through its shared "
    "connection or by its BigQuery path. Name it the way `agnes catalog` lists it (the catalog name, not "
    "dataset.table) in a query run with /api/query (agnes query) or the MCP query tool."
)

_PART = r'"(?:[^"]|"")*"|`[^`]*`|\[[^\]]*\]|[A-Za-z0-9_$]+'
_CHAIN = re.compile(rf"(?:{_PART})(?:\s*\.\s*(?:{_PART}))*")
_SPLIT_PART = re.compile(_PART)
_SQL_TAKING_FUNCTIONS = frozenset({"query", "query_table"})
_BIGQUERY_CATALOGS = frozenset({"bigquery", "bq"})

_PARSE_LOCK = threading.Lock()
_PARSE_CONN: Any = None


def _parse_connection() -> Any:
    global _PARSE_CONN
    with _PARSE_LOCK:
        if _PARSE_CONN is None:
            from src.duckdb_conn import _open_duckdb

            _PARSE_CONN = _open_duckdb(":memory:")
    return _PARSE_CONN


def _unquote(part: str) -> list[str]:
    if part.startswith('"') and part.endswith('"') and len(part) >= 2:
        return [part[1:-1].replace('""', '"').lower()]
    if part.startswith("`") and part.endswith("`") and len(part) >= 2:
        return [p.strip().lower() for p in part[1:-1].split(".") if p.strip()]
    if part.startswith("[") and part.endswith("]") and len(part) >= 2:
        return [part[1:-1].lower()]
    return [part.lower()]


def _duckdb_comments_blanked(text: str) -> str:
    from app.api.query import _scan_and_mask_sql

    return _scan_and_mask_sql(text, mask_comments=True, strict=False, mask_literals=False)


def _bigquery_comments_blanked(text: str) -> str:
    from src.sql_masking import mask_engine_sql

    return mask_engine_sql(text, dialect="bigquery", mask_literals=False, mask_identifiers=False)


def _readings(text: str) -> Iterator[str]:
    yield text
    for blank in (_duckdb_comments_blanked, _bigquery_comments_blanked):
        masked = text
        with contextlib.suppress(ValueError):
            masked = blank(text)
        if masked != text:
            yield masked


def _chains(text: str) -> Iterator[list[str]]:
    for reading in _readings(text):
        yield from _reading_chains(reading)


def _reading_chains(text: str) -> Iterator[list[str]]:
    for match in _CHAIN.finditer(text):
        parts: list[str] = []
        for raw in _SPLIT_PART.findall(match.group(0)):
            parts.extend(_unquote(raw))
        if parts:
            yield parts


def _registry_targets(row: Mapping[str, Any]) -> set[tuple[str, str]]:
    from connectors.bigquery.access import bq_row_target

    targets: set[tuple[str, str]] = set()
    bucket, source_table = row.get("bucket"), row.get("source_table")
    if bucket and source_table:
        targets.add((str(bucket).lower(), str(source_table).lower()))
    dataset, table, _project = bq_row_target(dict(row))
    if dataset and table:
        targets.add((str(dataset).lower(), str(table).lower()))
    return targets


def _row_names(row: Mapping[str, Any]) -> set[str]:
    from src.registry_view_name import view_name_for_registry_row

    return {str(key).lower() for key in (row.get("name"), view_name_for_registry_row(row)) if key}


@dataclass(frozen=True)
class PassthroughProtection:
    names: frozenset[str] = field(default_factory=frozenset)
    paths: frozenset[tuple[str, str]] = field(default_factory=frozenset)
    withheld: frozenset[str] = field(default_factory=frozenset)
    unresolved: bool = False

    @classmethod
    def unresolvable(cls, rows: Iterable[Mapping[str, Any]] = ()) -> PassthroughProtection:
        known = cls.for_rows(rows)
        return cls(names=known.names, paths=known.paths, unresolved=True)

    @classmethod
    def for_rows(
        cls, rows: Iterable[Mapping[str, Any]], *, withheld: Iterable[Mapping[str, Any]] = ()
    ) -> PassthroughProtection:
        names: set[str] = set()
        paths: set[tuple[str, str]] = set()
        for row in rows:
            names |= _row_names(row)
            paths |= _registry_targets(row)
        stored: set[str] = set()
        for row in withheld:
            stored |= _row_names(row)
        return cls(names=frozenset(names | stored), paths=frozenset(paths), withheld=frozenset(stored))

    def __bool__(self) -> bool:
        return self.unresolved or bool(self.names or self.paths)

    def refusal(self, text: str | None = None) -> SourceAccessRefusal:
        if self.unresolved:
            from src.source_access.refusals import EnforcementUnresolvable

            return EnforcementUnresolvable("registry_unreadable")
        if text is not None and self.withheld and PassthroughProtection(names=self.withheld).touches(text):
            from src.source_access.stored_results import STORED_RESULT_FINAL_HINT

            return SourceAccessRefusal("passthrough_path_unsupported", hint=STORED_RESULT_FINAL_HINT)
        return SourceAccessRefusal("passthrough_path_unsupported", hint=PASSTHROUGH_READ_HINT)

    def _chain_hit(self, parts: list[str], *, by_name: bool) -> bool:
        if self.unresolved and parts and parts[0] in _BIGQUERY_CATALOGS and len(parts) > 1:
            return True
        if by_name and any(p in self.names for p in parts):
            return True
        return any((parts[i], parts[i + 1]) in self.paths for i in range(len(parts) - 1))

    def _text_hit(self, text: str, *, by_name: bool) -> bool:
        return any(self._chain_hit(parts, by_name=by_name) for parts in _chains(text))

    def touches_bigquery_sql(self, sql: str) -> bool:
        return self.unresolved or (bool(self) and self._text_hit(sql, by_name=False))

    def touches(self, sql: str) -> bool:
        if not self:
            return False
        document = _serialize(sql)
        if document is None:
            return self.unresolved or self._text_hit(sql, by_name=True)
        return self._tree_hit(document)

    def _tree_hit(self, document: Any) -> bool:
        stack = [document]
        while stack:
            node = stack.pop()
            if isinstance(node, dict):
                kind = node.get("type")
                if kind == "BASE_TABLE" and self._base_table_hit(node):
                    return True
                if kind == "TABLE_FUNCTION" and self._table_function_hit(node.get("function") or {}):
                    return True
                stack.extend(node.values())
            elif isinstance(node, list):
                stack.extend(node)
        return False

    def _base_table_hit(self, node: Mapping[str, Any]) -> bool:
        parts = [str(node.get(k) or "").lower() for k in ("catalog_name", "schema_name", "table_name") if node.get(k)]
        return bool(parts) and (parts[-1] in self.names or self._chain_hit(parts, by_name=False))

    def _table_function_hit(self, function: Mapping[str, Any]) -> bool:
        name = str(function.get("function_name") or "").lower()
        if self.unresolved and name.startswith("bigquery_"):
            return True
        sql_taking = name.startswith("bigquery_") or name in _SQL_TAKING_FUNCTIONS
        by_name = not name.startswith("bigquery_")
        for child in function.get("children") or []:
            if not _is_constant(child):
                if sql_taking:
                    return True
                continue
            value = (child.get("value") or {}).get("value")
            if isinstance(value, str) and self._text_hit(value, by_name=by_name):
                return True
        return False


def _is_constant(node: Any) -> bool:
    return isinstance(node, dict) and node.get("class") == "CONSTANT"


def _serialize(sql: str) -> Any:
    try:
        cursor = _parse_connection().cursor()
        try:
            row = cursor.execute("SELECT json_serialize_sql(?)", [sql]).fetchone()
        finally:
            cursor.close()
        document = json.loads(row[0]) if row and row[0] else None
    except (duckdb.Error, ValueError, TypeError):
        return None
    if not isinstance(document, dict) or document.get("error"):
        return None
    return document


def _statement_text(query: Any) -> str | None:
    if isinstance(query, str):
        return query
    text = getattr(query, "query", None)
    return text if isinstance(text, str) else None


class PassthroughReadGuard:
    def __init__(self, conn: Any, protection: PassthroughProtection) -> None:
        self._conn = conn
        self._protection = protection

    def _check(self, query: Any) -> None:
        text = _statement_text(query)
        if text is None or self._protection.touches(text):
            raise self._protection.refusal(text)

    def _check_name(self, name: str) -> None:
        if self._protection._text_hit(str(name), by_name=True):
            raise self._protection.refusal(str(name))

    def _same(self, result: Any) -> Any:
        return self if result is self._conn else result

    def execute(self, query: Any, *args: Any, **kwargs: Any) -> Any:
        self._check(query)
        return self._same(self._conn.execute(query, *args, **kwargs))

    def executemany(self, query: Any, *args: Any, **kwargs: Any) -> Any:
        self._check(query)
        return self._same(self._conn.executemany(query, *args, **kwargs))

    def _relation(self, result: Any) -> Any:
        return _GuardedRelation(result, self._protection) if isinstance(result, duckdb.DuckDBPyRelation) else result

    def sql(self, query: Any, *args: Any, **kwargs: Any) -> Any:
        self._check(query)
        return self._relation(self._conn.sql(query, *args, **kwargs))

    def query(self, query: Any, *args: Any, **kwargs: Any) -> Any:
        self._check(query)
        return self._relation(self._conn.query(query, *args, **kwargs))

    def from_query(self, query: Any, *args: Any, **kwargs: Any) -> Any:
        self._check(query)
        return self._relation(self._conn.from_query(query, *args, **kwargs))

    def table(self, name: str, *args: Any, **kwargs: Any) -> Any:
        self._check_name(name)
        return self._relation(self._conn.table(name, *args, **kwargs))

    def view(self, name: str, *args: Any, **kwargs: Any) -> Any:
        self._check_name(name)
        return self._relation(self._conn.view(name, *args, **kwargs))

    def cursor(self) -> PassthroughReadGuard:
        return PassthroughReadGuard(self._conn.cursor(), self._protection)

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)


class _GuardedRelation:
    def __init__(self, relation: Any, protection: PassthroughProtection) -> None:
        self._relation = relation
        self._protection = protection

    def _refuse(self, text: str | None = None) -> None:
        raise self._protection.refusal(text)

    def _wrap(self, result: Any) -> Any:
        return _GuardedRelation(result, self._protection) if isinstance(result, duckdb.DuckDBPyRelation) else result

    def query(self, view_name: str, sql_query: str, *args: Any, **kwargs: Any) -> Any:
        if self._protection.touches(sql_query):
            self._refuse(sql_query)
        return self._wrap(self._relation.query(view_name, sql_query, *args, **kwargs))

    def __getattr__(self, name: str) -> Any:
        attr = getattr(self._relation, name)
        if not callable(attr):
            return attr

        def _call(*args: Any, **kwargs: Any) -> Any:
            for value in (*args, *kwargs.values()):
                if isinstance(value, str) and self._protection._text_hit(value, by_name=True):
                    self._refuse(value)
            return self._wrap(attr(*args, **kwargs))

        return _call

    def __len__(self) -> int:
        return len(self._relation)

    def __repr__(self) -> str:
        return repr(self._relation)

    def __str__(self) -> str:
        return str(self._relation)


def rows_named_by(sql: str, rows: Iterable[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    document = _serialize(sql)
    found: list[Mapping[str, Any]] = []
    for row in rows:
        named = PassthroughProtection.for_rows([row])
        hit = named._tree_hit(document) if document is not None else named._text_hit(sql, by_name=True)
        if hit:
            found.append(row)
    return found


def guard_reader(conn: Any, protection: PassthroughProtection) -> Any:
    if not protection:
        return conn
    return PassthroughReadGuard(conn, protection)
