from __future__ import annotations

import json
import re
import threading
from collections.abc import Iterable, Mapping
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
_EXTRACT_CATALOG = "bigquery"
_CATALOG_WORD = re.compile(r"\b(?:bq|bigquery)\b", re.IGNORECASE)

_PARSE_LOCK = threading.Lock()
_PARSE_CONN: Any = None


def _parse_connection() -> Any:
    global _PARSE_CONN
    with _PARSE_LOCK:
        if _PARSE_CONN is None:
            from src.duckdb_conn import _open_duckdb

            _PARSE_CONN = _open_duckdb(":memory:")
    return _PARSE_CONN


_BIGQUERY_ESCAPE = re.compile(
    r"\\(?:[xX]([0-9A-Fa-f]{2})|u([0-9A-Fa-f]{4})|U([0-9A-Fa-f]{8})|([0-7]{3})|(.))", re.DOTALL
)
_BIGQUERY_SIMPLE_ESCAPES = {"a": "\a", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t", "v": "\v"}


def _decode_bigquery_escape(match: re.Match[str]) -> str:
    hex_code, short, long, octal, other = match.groups()
    if other is not None:
        return _BIGQUERY_SIMPLE_ESCAPES.get(other, other)
    value = int(hex_code or short or long, 16) if octal is None else int(octal, 8)
    return chr(value) if value <= 0x10FFFF else match.group(0)


def _decode_bigquery_escapes(text: str) -> str:
    return _BIGQUERY_ESCAPE.sub(_decode_bigquery_escape, text) if "\\" in text else text


def _unquote(part: str) -> list[str]:
    if part.startswith('"') and part.endswith('"') and len(part) >= 2:
        return [part[1:-1].replace('""', '"').lower()]
    if part.startswith("`") and part.endswith("`") and len(part) >= 2:
        return [p.strip().lower() for p in _decode_bigquery_escapes(part[1:-1]).split(".") if p.strip()]
    if part.startswith("[") and part.endswith("]") and len(part) >= 2:
        return [part[1:-1].lower()]
    return [part.lower()]


def _bigquery_comments_blanked(text: str) -> str:
    from src.sql_masking import mask_engine_sql

    return mask_engine_sql(text, dialect="bigquery", mask_literals=False, mask_identifiers=False)


_TOKEN_WORD = re.compile(r"[\w$]+")
_NAME_TOKENS = frozenset({"identifier", "keyword"})
_NESTED_STRING_DEPTH = 3


@dataclass
class _Reading:
    chains: list[list[str]] = field(default_factory=list)
    complete: bool = True


def _token_kind(kind: Any) -> str:
    return str(getattr(kind, "name", kind)).rsplit(".", 1)[-1].lower()


def _quoted_identifier(slice_: str) -> str | None:
    i, n = 1, len(slice_)
    while i < n:
        if slice_[i] == '"':
            if i + 1 < n and slice_[i + 1] == '"':
                i += 2
                continue
            return slice_[1:i].replace('""', '"').lower()
        i += 1
    return None


def _token_name(slice_: str) -> str | None:
    if slice_.startswith('"'):
        return _quoted_identifier(slice_)
    word = _TOKEN_WORD.match(slice_)
    return word.group(0).lower() if word else None


def _string_body(slice_: str) -> str | None:
    if slice_[:1] in ("E", "e") and slice_[1:2] == "'":
        return _single_quoted(slice_[1:], backslash=True)
    if slice_.startswith("'"):
        return _single_quoted(slice_, backslash=False)
    if slice_.startswith("$"):
        close = slice_.find("$", 1)
        if close == -1:
            return None
        delimiter = slice_[: close + 1]
        end = slice_.find(delimiter, close + 1)
        return slice_[close + 1 : end] if end != -1 else None
    return None


def _single_quoted(slice_: str, *, backslash: bool) -> str | None:
    out: list[str] = []
    i, n = 1, len(slice_)
    while i < n:
        ch = slice_[i]
        if backslash and ch == "\\" and i + 1 < n:
            out.append(slice_[i + 1])
            i += 2
            continue
        if ch == "'":
            if i + 1 < n and slice_[i + 1] == "'":
                out.append("'")
                i += 2
                continue
            return "".join(out)
        out.append(ch)
        i += 1
    return None


def _duckdb_token_reading(text: str, depth: int) -> _Reading:
    reading = _Reading()
    try:
        tokens = duckdb.tokenize(text)
    except (duckdb.Error, ValueError, TypeError, RuntimeError):
        reading.complete = False
        return reading
    chain: list[str] = []
    joined = False
    for index, (offset, kind) in enumerate(tokens):
        end = tokens[index + 1][0] if index + 1 < len(tokens) else len(text)
        slice_ = text[offset:end]
        token = _token_kind(kind)
        if token in _NAME_TOKENS and (name := _token_name(slice_)) is not None:
            if chain and not joined:
                reading.chains.append(chain)
                chain = []
            chain.append(name)
            joined = False
            continue
        if token == "operator" and slice_.startswith(".") and chain:
            joined = True
            continue
        if token == "operator" and slice_.startswith("`"):
            continue
        if chain:
            reading.chains.append(chain)
        chain, joined = [], False
        if token == "string_const" and depth < _NESTED_STRING_DEPTH:
            body = _string_body(slice_)
            if body is None:
                reading.complete = False
            else:
                nested = _read(body, depth + 1)
                reading.chains.extend(nested.chains)
                reading.complete = reading.complete and nested.complete
    if chain:
        reading.chains.append(chain)
    return reading


def _regex_chains(text: str) -> list[list[str]]:
    chains: list[list[str]] = []
    for match in _CHAIN.finditer(text):
        parts: list[str] = []
        for raw in _SPLIT_PART.findall(match.group(0)):
            parts.extend(_unquote(raw))
        if parts:
            chains.append(parts)
    return chains


def _read(text: str, depth: int = 0) -> _Reading:
    reading = _duckdb_token_reading(text, depth)
    reading.chains.extend(_regex_chains(text))
    try:
        blanked = _bigquery_comments_blanked(text)
    except ValueError:
        reading.complete = False
    else:
        if blanked != text:
            reading.chains.extend(_regex_chains(blanked))
    return reading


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


def _row_ids(rows: Iterable[Mapping[str, Any]]) -> frozenset[str]:
    return frozenset(str(row.get("id")).lower() for row in rows if row.get("id"))


@dataclass(frozen=True)
class PassthroughProtection:
    names: frozenset[str] = field(default_factory=frozenset)
    paths: frozenset[tuple[str, str]] = field(default_factory=frozenset)
    withheld: frozenset[str] = field(default_factory=frozenset)
    unresolved: bool = False
    ids: frozenset[str] = field(default_factory=frozenset)
    withheld_ids: frozenset[str] = field(default_factory=frozenset)

    @classmethod
    def unresolvable(cls, rows: Iterable[Mapping[str, Any]] = ()) -> PassthroughProtection:
        known = cls.for_rows(rows)
        return cls(names=known.names, paths=known.paths, unresolved=True, ids=known.ids)

    @classmethod
    def for_rows(
        cls, rows: Iterable[Mapping[str, Any]], *, withheld: Iterable[Mapping[str, Any]] = ()
    ) -> PassthroughProtection:
        rows, withheld = list(rows), list(withheld)
        names: set[str] = set()
        paths: set[tuple[str, str]] = set()
        for row in rows:
            names |= _row_names(row)
            paths |= _registry_targets(row)
        stored: set[str] = set()
        for row in withheld:
            stored |= _row_names(row)
        stored_ids = _row_ids(withheld)
        return cls(
            names=frozenset(names | stored),
            paths=frozenset(paths),
            withheld=frozenset(stored),
            ids=_row_ids(rows) | stored_ids,
            withheld_ids=stored_ids,
        )

    def __bool__(self) -> bool:
        return self.unresolved or bool(self.names or self.paths or self.ids)

    def refusal(self, text: str | None = None) -> SourceAccessRefusal:
        if self.unresolved:
            from src.source_access.refusals import EnforcementUnresolvable

            return EnforcementUnresolvable("registry_unreadable")
        if (
            text is not None
            and self.withheld
            and PassthroughProtection(names=self.withheld, ids=self.withheld_ids).touches(text)
        ):
            from src.source_access.stored_results import STORED_RESULT_FINAL_HINT

            return SourceAccessRefusal(
                "passthrough_path_unsupported", hint=STORED_RESULT_FINAL_HINT, variant="stored_result_final"
            )
        return SourceAccessRefusal(
            "passthrough_path_unsupported", hint=PASSTHROUGH_READ_HINT, variant="passthrough_read"
        )

    def _chain_hit(self, parts: list[str], *, by_name: bool) -> bool:
        if self.unresolved and parts and parts[0] in _BIGQUERY_CATALOGS and len(parts) > 1:
            return True
        if by_name and any(p in self.names for p in parts):
            return True
        if self._extract_id_hit(parts):
            return True
        return any((parts[i], parts[i + 1]) in self.paths for i in range(len(parts) - 1))

    def _text_hit(self, text: str, *, by_name: bool) -> bool:
        reading = _read(text)
        if any(self._chain_hit(parts, by_name=by_name) for parts in reading.chains):
            return True
        return not reading.complete and self._mentioned(text, by_name=by_name)

    def _mentioned(self, text: str, *, by_name: bool) -> bool:
        if self.unresolved:
            return True
        words = {part for path in self.paths for part in path}
        if by_name:
            words |= self.names | self.ids
        lowered = {text.lower(), _decode_bigquery_escapes(text).lower()}
        return any(word and word in candidate for word in words for candidate in lowered)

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

    def _extract_id_hit(self, parts: list[str]) -> bool:
        return len(parts) > 1 and parts[0] == _EXTRACT_CATALOG and any(p in self.ids for p in parts[1:])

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


def _names_a_readable_extract_view(parts: list[str], views: frozenset[str]) -> bool:
    if parts[0] != _EXTRACT_CATALOG:
        return False
    if len(parts) == 2:
        return parts[1] in views
    return len(parts) == 3 and parts[1] == "main" and parts[2] in views


def _attached_project_targets(rows: Iterable[Mapping[str, Any]], default_project: str | None) -> set[tuple[str, str]]:
    from src.source_access.modes import physical_target

    attached = str(default_project or "").lower() or None
    found: set[tuple[str, str]] = set()
    for row in rows:
        target = physical_target(row, default_project)
        if target is not None and target[0] == attached:
            found.add((target[1], target[2]))
    return found


def _local_names_never_read_as_a_catalog(sql: str) -> frozenset[str]:
    document = _serialize(sql)
    if document is None:
        return frozenset()
    declared: set[str] = set()
    catalogs: set[str] = set()
    stack: list[Any] = [document]
    while stack:
        node = stack.pop()
        if isinstance(node, list):
            stack.extend(node)
            continue
        if not isinstance(node, dict):
            continue
        if node.get("type") == "BASE_TABLE":
            qualifier = node.get("catalog_name") or node.get("schema_name")
            if qualifier:
                catalogs.add(str(qualifier).lower())
        if node.get("class") == "FUNCTION":
            qualifier = node.get("catalog") or node.get("schema")
            if qualifier:
                catalogs.add(str(qualifier).lower())
        if node.get("class") is None and node.get("alias"):
            declared.add(str(node["alias"]).lower())
        cte_map = node.get("cte_map")
        if isinstance(cte_map, dict):
            declared.update(str(e.get("key") or "").lower() for e in cte_map.get("map") or [] if isinstance(e, dict))
        stack.extend(node.values())
    return frozenset((declared & _BIGQUERY_CATALOGS) - catalogs)


def unregistered_bigquery_paths(
    sql: str,
    rows: Iterable[Mapping[str, Any]],
    *,
    default_project: str | None,
    extract_views: Iterable[str] = (),
) -> list[str]:
    registered = _attached_project_targets(rows, default_project)
    views = frozenset(str(view).lower() for view in extract_views)
    reading = _duckdb_token_reading(sql, _NESTED_STRING_DEPTH)
    found: list[str] = []
    local_names: frozenset[str] | None = None
    for parts in reading.chains:
        if len(parts) < 2 or parts[0] not in _BIGQUERY_CATALOGS:
            continue
        if local_names is None:
            local_names = _local_names_never_read_as_a_catalog(sql)
        if parts[0] in local_names:
            continue
        if _names_a_readable_extract_view(parts, views):
            continue
        if len(parts) < 3 or (parts[1], parts[2]) not in registered:
            spelled = ".".join(parts[:3])
            if spelled not in found:
                found.append(spelled)
    if not reading.complete and not found and _CATALOG_WORD.search(sql):
        found.append("an unreadable statement naming a BigQuery catalog")
    return found


def guard_reader(conn: Any, protection: PassthroughProtection) -> Any:
    if not protection:
        return conn
    return PassthroughReadGuard(conn, protection)
