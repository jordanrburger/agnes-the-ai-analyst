"""The ``queries.json`` an artifact version carries — model and validation.

Spec: ``docs/superpowers/specs/2026-09-22-artifacts-wave2-design.md`` §2.2
and §2.4. A version bundle may ship one object next to ``index.html``::

    {"schema": 1,
     "queries": [{"name": "revenue_by_region", "sql": "SELECT …",
                  "description": "…", "max_rows": 5000}]}

Two rules make this safe, and both live here so publish time and execution
time cannot drift apart:

1. **The SQL is exactly what an analyst may type.** Validation runs the same
   guard ``POST /api/query`` runs (``app.api.query._assert_select_only``) —
   not a copy of it — plus an explicit refusal of the token classes the spec
   names, so a future relaxation of the route's list cannot quietly widen
   what an artifact may execute. Authorization is NOT decided here: the
   query still runs under a real identity through ``run_catalog_query``, and
   that identity's catalog RBAC and access policies are what filter rows.
2. **A remote table is refused unless the artifact says otherwise.**
   ``query_mode='remote'`` statements cost money on somebody else's
   warehouse and a document can re-run them on every reader's visit, so they
   are opt-in per artifact (``remote_allowed``).

Validation is re-run at execution, never assumed from publish time: the
catalog moves (a table becomes remote) and the settings move
(``remote_allowed`` is switched off) while the bundle stays immutable.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import threading
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from typing import Any

from cachetools import LRUCache

from src.artifacts import reader_params
from src.artifacts.errors import ArtifactError
from src.semantic.certified_query import CertifiedQueryError
from src.sql_length import max_sql_bytes

#: Schema version of the document itself. Only ``1`` exists; an unknown
#: value is refused rather than guessed at, because guessing means running
#: SQL whose surrounding contract we do not understand.
SCHEMA_VERSION = 1

#: Query-name grammar. Lowercase snake because the name is both the key a
#: document uses (``Agnes.data("revenue_by_region")``) and an object key
#: segment (``artifacts/{id}/data/g{gen}.{run}/{name}.json``) — one spelling for both, and no
#: character that could escape a path segment.
NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")

MAX_QUERIES = 50
MAX_SQL_CHARS = 20_000
MAX_DESCRIPTION_CHARS = 500

HARD_MAX_ROWS = 50_000

OVER_FETCHES = "fetches"
HARD_MAX_FETCHES = 50
HARD_MAX_FETCH_PAGES = 100
MAX_FETCH_COLUMNS = 64
MAX_ARGUMENTS_BYTES = 16_384
MAX_ARGUMENTS_DEPTH = 16
MAX_CONCAT_PARTS = 16
MAX_CONCAT_CHARS = 2000
MAX_DAYS_AGO = 36_500
MAX_PAGE_START = 1_000_000
FETCH_COLUMN_TYPES = ("VARCHAR", "BIGINT", "DOUBLE", "BOOLEAN", "DATE", "TIMESTAMP", "JSON")
MAX_DECIMAL_PRECISION = 38
DECIMAL_TYPE_RE = re.compile(r"^DECIMAL\(([1-9]\d?),(0|[1-9]\d?)\)$")
RELATIVE_DATE = "$relative_date"
CONCAT = "$concat"
SOURCE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]{0,127}$")
TOOL_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.\-]{0,127}$")
ARG_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_\-]{0,127}$")
_PATH_SEGMENT = r"[A-Za-z0-9_\-](?:[A-Za-z0-9_\- ]{0,126}[A-Za-z0-9_\-])?"
PATH_RE = re.compile(rf"^{_PATH_SEGMENT}(?:\.{_PATH_SEGMENT}){{0,15}}$")
_FETCH_KEYS = frozenset(
    {
        "name",
        "source",
        "tool",
        "arguments",
        "rows_path",
        "columns",
        "paging",
        "incomplete_path",
        "missing_rows_are_empty",
        "max_pages",
        "dedupe_on",
        "key_column",
    }
)
_COLUMN_KEYS = frozenset({"name", "path", "type", "required"})
_DOCUMENT_KEYS = frozenset({"schema", "queries", "fetches"})
_CURSOR_KEYS = frozenset({"cursor_arg", "next_cursor_path", "has_more_path"})
_PAGE_KEYS = frozenset({"page_arg", "per_page_arg", "start", "total_path"})
_ABSENT = object()

#: Refused outright, on top of whatever the query route's own guard catches.
#: Spec §2.4 names these; keeping our own list means the artifact surface
#: fails closed even if the shared guard is relaxed for analysts one day.
#:
#: Patterns, not substrings: a column named ``export_date`` or ``read_count``
#: is ordinary catalog SQL, and a guard that refuses it teaches authors that
#: the validator is noise. Each pattern matches the token in the position it
#: would have to occupy to do harm — a statement keyword at a word boundary,
#: or a function name immediately followed by its open paren.
_REFUSED_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\battach\b"), "ATTACH is not allowed in an artifact query"),
    (re.compile(r"\bdetach\b"), "DETACH is not allowed in an artifact query"),
    (re.compile(r"\binstall\b"), "INSTALL is not allowed in an artifact query"),
    (re.compile(r"\bload\b"), "LOAD is not allowed in an artifact query"),
    (re.compile(r"\bcopy\b"), "COPY is not allowed in an artifact query"),
    (re.compile(r"\bexport\s+database\b"), "EXPORT DATABASE is not allowed in an artifact query"),
    (re.compile(r"\bimport\s+database\b"), "IMPORT DATABASE is not allowed in an artifact query"),
    (re.compile(r"\bread_[a-z0-9_]*\s*\("), "file-reading functions (read_*) are not allowed in an artifact query"),
    (re.compile(r"\bglob\s*\("), "glob() is not allowed in an artifact query"),
    (re.compile(r"\bparquet_scan\s*\("), "parquet_scan() is not allowed in an artifact query"),
    (re.compile(r"\b(?:https?|s3|gcs|gs|az|r2)://"), "URLs are not allowed in an artifact query"),
)


class InvalidQueries(ArtifactError):
    """``queries.json`` does not validate — with one finding per query.

    Per-query findings rather than a single message because the author is
    fixing a document, and "query 3 of 8 names a remote table" is the
    difference between a one-line edit and a hunt.
    """

    def __init__(self, findings: list[dict[str, Any]], *, message: str | None = None) -> None:
        count = len(findings)
        super().__init__(
            "invalid_queries",
            422,
            message or f"{count} quer{'y' if count == 1 else 'ies'} in this artifact cannot be published",
            hint="fix the listed queries in queries.json; artifact SQL is read-only catalog SQL, like `agnes query`",
        )
        self.findings = findings

    def as_dict(self) -> dict[str, Any]:
        body = super().as_dict()
        body["findings"] = self.findings
        return body


class MetricRefused(Exception):
    pass


@dataclass(frozen=True, slots=True)
class Query:
    name: str
    sql: str
    description: str | None
    max_rows: int | None
    metric: dict[str, Any] | None = None
    pin: dict[str, Any] | None = None
    reader_filters: tuple[str, ...] = ()
    reader_time_range: bool = False
    certified: dict[str, Any] | None = None
    parameters: tuple[dict[str, Any], ...] = ()
    over: str | None = None
    artifact_id: str | None = field(default=None, compare=False)
    lock: bool | None = field(default=None, compare=False)

    @property
    def over_fetches(self) -> bool:
        return self.over == OVER_FETCHES

    @property
    def metric_id(self) -> str:
        return str((self.metric or {})["id"])

    @property
    def certified_slug(self) -> str:
        return str((self.certified or {})["slug"])

    @property
    def pinned_tables(self) -> list[str]:
        pin = self.pin or {}
        if self.certified is not None:
            return [str(t) for t in pin.get("tables") or []]
        return [str(pin["table"])] if pin.get("table") else []

    @property
    def request(self) -> dict[str, Any]:
        metric = self.metric or {}
        return {
            "dimensions": list(metric.get("dimensions") or []),
            "filters": dict(metric.get("filters") or {}),
            "time_range": dict(metric.get("time_range") or {}),
            "grain": metric.get("grain"),
        }

    @property
    def _declared_limit(self) -> dict[str, int]:
        return {} if self.max_rows is None else {"max_rows": self.max_rows}

    def as_dict(self) -> dict[str, Any]:
        if self.certified is not None:
            out_certified: dict[str, Any] = {
                "name": self.name,
                "sql": None,
                "description": self.description,
                **self._declared_limit,
                "certified_query": self.certified_slug,
                "params": dict(self.certified.get("params") or {}),
            }
            if self.pin is not None:
                out_certified["pin"] = dict(self.pin)
            return out_certified
        if self.metric is None:
            out_sql: dict[str, Any] = {
                "name": self.name,
                "sql": self.sql,
                "description": self.description,
                **self._declared_limit,
            }
            if self.parameters:
                out_sql["parameters"] = [dict(p) for p in self.parameters]
            if self.over is not None:
                out_sql["over"] = self.over
            return out_sql
        out: dict[str, Any] = {
            "name": self.name,
            "sql": None,
            "description": self.description,
            **self._declared_limit,
            "metric": self.metric_id,
            **self.request,
        }
        if self.pin is not None:
            out["pin"] = dict(self.pin)
        if self.reader_filters:
            out["reader_filters"] = list(self.reader_filters)
        if self.reader_time_range:
            out["reader_time_range"] = True
        return out


@dataclass(frozen=True, slots=True)
class Fetch:
    name: str
    source: str
    tool: str
    arguments: dict[str, Any]
    rows_path: str
    columns: tuple[dict[str, Any], ...]
    max_pages: int = 1
    paging: dict[str, Any] | None = None
    incomplete_path: str | None = None
    dedupe_on: str | None = None
    missing_rows_are_empty: bool = False
    key_column: str | None = None

    @property
    def tool_ref(self) -> str:
        return f"{self.source}/{self.tool}"

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "name": self.name,
            "source": self.source,
            "tool": self.tool,
            "arguments": json.loads(json.dumps(self.arguments)),
            "rows_path": self.rows_path,
            "columns": [dict(c) for c in self.columns],
            "max_pages": self.max_pages,
        }
        if self.paging is not None:
            out["paging"] = dict(self.paging)
        if self.incomplete_path is not None:
            out["incomplete_path"] = self.incomplete_path
        if self.dedupe_on is not None:
            out["dedupe_on"] = self.dedupe_on
        if self.missing_rows_are_empty:
            out["missing_rows_are_empty"] = True
        if self.key_column is not None:
            out["key_column"] = self.key_column
        return out


@dataclass(frozen=True, slots=True)
class Manifest:
    queries: tuple[Query, ...]
    fetches: tuple[Fetch, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"schema": SCHEMA_VERSION, "queries": [q.as_dict() for q in self.queries]}
        if self.fetches:
            out["fetches"] = [f.as_dict() for f in self.fetches]
        return out

    @property
    def fetch_names(self) -> list[str]:
        return [f.name for f in self.fetches]

    def to_json(self) -> bytes:
        """The exact bytes stored as ``queries.json`` — canonical, so the
        same manifest always hashes and stores identically."""
        return json.dumps(self.as_dict(), sort_keys=True, separators=(",", ":")).encode("utf-8")

    @property
    def hash(self) -> str:
        """SHA-256 over the canonical JSON.

        This is what the data token pins (``qh``): a reader holding a token
        minted for one set of queries cannot use it against another, so a
        new version's data is never served through an old version's token.
        """
        return hashlib.sha256(self.to_json()).hexdigest()

    def metric_usage(self) -> list[dict[str, str]]:
        return [
            {"query_name": q.name, "metric_id": q.metric_id, "approval_id": str((q.pin or {})["approval_id"])}
            for q in self.queries
            if q.metric is not None and q.pin is not None
        ]

    def certified_usage(self) -> list[dict[str, str]]:
        return [
            {
                "query_name": q.name,
                "certified_query_id": str((q.pin or {})["certified_query_id"]),
                "certification_id": str((q.pin or {})["certification_id"]),
            }
            for q in self.queries
            if q.certified is not None and q.pin is not None
        ]

    def bound_to(self, artifact_id: str | None) -> Manifest:
        if not any(q.certified is not None for q in self.queries):
            return self
        return replace(self, queries=tuple(replace(q, artifact_id=artifact_id) for q in self.queries))

    def with_lock_choices(self, choices: dict[str, bool]) -> Manifest:
        if not any(q.name in choices for q in self.queries):
            return self
        return replace(
            self, queries=tuple(replace(q, lock=choices[q.name]) if q.name in choices else q for q in self.queries)
        )

    def lock_choices(self) -> dict[str, bool]:
        return {q.name: q.lock for q in self.queries if q.lock is not None}

    def get(self, name: str) -> Query | None:
        for query in self.queries:
            if query.name == name:
                return query
        return None

    @property
    def names(self) -> list[str]:
        return [q.name for q in self.queries]

    def __bool__(self) -> bool:
        return bool(self.queries)


EMPTY = Manifest(queries=())


MetricPinner = Callable[[Query], tuple[Query, str]]
CertifiedPinner = Callable[[Query], tuple[Query, str, frozenset[str]]]

_AUTHOR_REFUSED_KEYS = ("pin", "pins", "approval_id", "definition_hash", "evidence", "compiled_sql", "verification")
_METRIC_PARAM_KEYS = ("dimensions", "filters", "time_range", "grain")
_PIN_KEYS = ("approval_id", "definition_hash", "table")
_READER_KEYS = ("reader_filters", "reader_time_range")
MAX_READER_FILTERS = 8
_CERTIFIED_PIN_KEYS = ("certified_query_id", "certification_id", "definition_hash", "reference_owner_user_id")


def lock_choices_of(raw: Any) -> dict[str, bool]:
    items = raw.get("queries") if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        return {}
    return {
        str(item.get("name") or "unnamed query")[:64]: item["lock"]
        for item in items[:MAX_QUERIES]
        if isinstance(item, dict) and isinstance(item.get("lock"), bool)
    }


def parse_manifest(raw: Any) -> Manifest:
    """Rebuild a manifest from already-validated JSON (the stored object).

    Deliberately NOT a re-validation: the stored bytes were validated when
    they were published, and the execution-time re-check is
    :func:`validate_manifest`, which the runner calls with the CURRENT
    catalog and settings. Splitting the two is what lets the re-check see a
    table that turned remote after publish.
    """
    return _shape(raw, trusted=True)[0]


def validate_manifest(
    raw: Any,
    *,
    remote_allowed: bool,
    catalog: Any,
    trusted: bool = False,
    metric_pinner: MetricPinner | None = None,
    certified_pinner: CertifiedPinner | None = None,
    fetch_gate: Any = None,
) -> Manifest:
    """Validate a query manifest, or raise :class:`InvalidQueries` (422).

    ``raw`` is either the whole document (``{"schema": 1, "queries": [...]}``)
    or the bare list of queries, because the API takes a list and the stored
    object is a document, and asking callers to wrap is a footgun with no
    upside.

    ``catalog`` is the table registry — a repository (anything with
    ``list_all()``) or a plain list of rows. Remote rows are matched the way
    the query path matches them — registry id, display name, registered
    physical path, per engine — so "would this statement run on a remote
    engine" is decided identically here and at execution (see
    :func:`_remote_reference`).
    """
    if not trusted and declares_fetches(raw):
        if fetch_gate is None:
            raise InvalidQueries([], message="fetches are not supported here")
        fetch_gate.require_enabled()
    manifest, findings = _shape(raw, collect=True, trusted=trusted)
    if findings:
        raise InvalidQueries(findings)

    remote_rows = _remote_rows(catalog) if not remote_allowed else []
    sql_limit = max_sql_bytes()
    rows_fingerprint = _rows_fingerprint(remote_rows)
    remote_hint = (
        "allow remote tables: send data_settings.remote_allowed=true when creating "
        "(agnes artifact create --remote --mode viewer), or run agnes artifact data-settings <id> --remote "
        "on an existing artifact; live data also needs data_mode viewer or shared"
    )
    remote_ids = {str(r.get("id")) for r in remote_rows}
    resolved: list[Query] = []
    for index, query in enumerate(manifest.queries):
        checked_sql = query.sql
        input_names: set[str] = set()
        if query.parameters:
            try:
                checked_sql = reader_params.table_sql(query)
            except CertifiedQueryError as exc:
                findings.append({"index": index, "name": query.name, "error": exc.message})
                resolved.append(query)
                continue
        if query.metric is not None or query.certified is not None:
            if trusted:
                for table in query.pinned_tables if query.metric is not None else ():
                    if table in remote_ids:
                        findings.append(
                            {"index": index, "name": query.name, "error": f"{table} is a remote table; {remote_hint}"}
                        )
                        break
                resolved.append(query)
                continue
            pinner: Callable[[Query], tuple[Any, ...]] | None
            pinner = metric_pinner if query.metric is not None else certified_pinner
            if pinner is None:
                kind = "metric" if query.metric is not None else "certified query"
                findings.append({"index": index, "name": query.name, "error": f"{kind} entries are not supported here"})
                resolved.append(query)
                continue
            try:
                query, checked_sql, *named = pinner(query)
                input_names = {n.casefold() for names in named for n in names}
            except MetricRefused as exc:
                findings.append({"index": index, "name": query.name, "error": str(exc)})
                resolved.append(query)
                continue
        resolved.append(query)
        error = _memoized_allowance(_SQL_ERROR_CACHE, (checked_sql, sql_limit), lambda sql=checked_sql: _sql_error(sql))
        if query.over_fetches:
            if error is None:
                error = _fetch_reference_error(checked_sql, manifest.fetch_names)
            if error is not None:
                findings.append({"index": index, "name": query.name, "error": error})
            continue
        if error is None and not remote_allowed:
            visible = [row for row in remote_rows if not _named_like(row, input_names)]
            remote = _memoized_allowance(
                _REMOTE_REFERENCE_CACHE,
                (checked_sql, _rows_fingerprint(visible) if input_names else rows_fingerprint),
                lambda sql=checked_sql, rows=visible: _remote_reference(sql, rows),
            )
            if remote is None:
                visible_ids = {str(row.get("id")) for row in visible} if input_names else remote_ids
                pinned_remote = next((t for t in query.pinned_tables if t in visible_ids), None)
                if pinned_remote is not None:
                    remote = f"{pinned_remote} is a remote table"
            if remote is not None:
                error = f"{remote}; {remote_hint}"
        if error is not None:
            findings.append({"index": index, "name": query.name, "error": error})
    if findings:
        raise InvalidQueries(findings)
    checked = Manifest(queries=tuple(resolved), fetches=manifest.fetches)
    if not trusted and checked.fetches:
        fetch_gate.admit(checked)
    return checked


def _named_like(row: dict[str, Any], names: set[str]) -> bool:
    return any(str(row.get(key) or "").casefold() in names for key in ("id", "name"))


def remote_refusal(sql: str, tables: list[str], catalog: Any) -> str | None:
    remote_rows = _remote_rows(catalog)
    found = _memoized_allowance(
        _REMOTE_REFERENCE_CACHE,
        (sql, _rows_fingerprint(remote_rows)),
        lambda: _remote_reference(sql, remote_rows),
    )
    if found is not None:
        return found
    remote_ids = {str(row.get("id")) for row in remote_rows}
    table = next((t for t in tables if t in remote_ids), None)
    return f"{table} is a remote table" if table is not None else None


def declares_fetches(raw: Any) -> bool:
    if isinstance(raw, Manifest):
        return bool(raw.fetches) or any(q.over is not None for q in raw.queries)
    items = raw.get("queries") if isinstance(raw, dict) else raw
    if isinstance(raw, dict) and "fetches" in raw and raw["fetches"] != []:
        return True
    return isinstance(items, list) and any(isinstance(item, dict) and "over" in item for item in items)


# ----------------------------------------------------------------------
# shape


def _shape(raw: Any, *, collect: bool = False, trusted: bool = False) -> tuple[Manifest, list[dict[str, Any]]]:
    """Structural validation: the document, the names, the field types.

    Structure failures are raised immediately even in ``collect`` mode — a
    document that is not a document has no per-query findings to report, and
    pretending otherwise produces a findings list about queries that were
    never parsed.
    """
    if raw is None:
        return EMPTY, []
    if isinstance(raw, Manifest):
        return raw, []
    raw_fetches: Any = _ABSENT
    if isinstance(raw, list):
        items: Any = raw
    elif isinstance(raw, dict):
        schema = raw.get("schema", SCHEMA_VERSION)
        if schema != SCHEMA_VERSION:
            raise InvalidQueries(
                [], message=f"queries.json schema {schema!r} is not supported (expected {SCHEMA_VERSION})"
            )
        unknown = sorted(str(key) for key in raw if key not in _DOCUMENT_KEYS)
        if unknown and not trusted:
            raise InvalidQueries(
                [], message=f"{unknown[0]} is not a queries.json field; a document has schema, queries and fetches"
            )
        if "queries" not in raw:
            raise InvalidQueries([], message="a queries.json document needs queries: a list, [] for none")
        items = raw["queries"]
        raw_fetches = raw["fetches"] if "fetches" in raw else _ABSENT
    else:
        raise InvalidQueries([], message="queries must be a list of queries or a queries.json document")
    if not isinstance(items, list):
        raise InvalidQueries([], message="queries must be a list")
    if len(items) > MAX_QUERIES:
        raise InvalidQueries([], message=f"an artifact may declare at most {MAX_QUERIES} queries ({len(items)} given)")

    findings: list[dict[str, Any]] = []
    queries: list[Query] = []
    seen: set[str] = set()
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            findings.append({"index": index, "name": None, "error": "each query must be an object"})
            continue
        name = item.get("name")
        sql = item.get("sql")
        description = item.get("description")
        max_rows = item.get("max_rows")
        metric_id = item.get("metric")
        is_metric = metric_id is not None
        certified_slug = item.get("certified_query")
        is_certified = certified_slug is not None
        error: str | None = None
        if not isinstance(name, str) or not NAME_RE.match(name):
            error = "name must match ^[a-z][a-z0-9_]{0,63}$"
        elif name in seen:
            error = "duplicate query name"
        elif sum(value is not None for value in (sql, metric_id, certified_slug)) > 1:
            error = "give exactly one of sql, metric or certified_query"
        elif not trusted and any(key in item for key in _AUTHOR_REFUSED_KEYS):
            error = "pins, approvals, evidence and compiled SQL are set by Agnes, not by the bundle"
        elif "over" in item and (over_error := _over_error(item, is_metric or is_certified)) is not None:
            error = over_error
        elif "lock" in item and not is_certified:
            error = "lock only applies to a certified query entry"
        elif is_metric:
            error = _metric_error(item, metric_id, trusted)
        elif is_certified:
            error = _certified_error(item, certified_slug, trusted)
        elif "params" in item:
            error = "params only apply to a certified query; a sql query declares parameters"
        elif any(key in item for key in (*_METRIC_PARAM_KEYS, *_READER_KEYS)):
            error = "dimensions, filters, time_range, grain, reader_filters and reader_time_range only apply to a metric query"
        elif not isinstance(sql, str) or not sql.strip():
            error = "give exactly one of sql, metric or certified_query"
        elif len(sql) > MAX_SQL_CHARS:
            error = f"sql is longer than {MAX_SQL_CHARS} characters"
        if error is None and "parameters" in item and (is_metric or is_certified):
            error = "parameters only apply to a sql query"
        elif error is None and "parameters" in item and not trusted:
            error = reader_params.declaration_error(str(sql), item["parameters"])
        if error is None and description is not None and not isinstance(description, str):
            error = "description must be a string"
        elif error is None and isinstance(description, str) and len(description) > MAX_DESCRIPTION_CHARS:
            error = f"description is longer than {MAX_DESCRIPTION_CHARS} characters"
        elif (
            error is None
            and max_rows is not None
            and (isinstance(max_rows, bool) or not isinstance(max_rows, int) or max_rows <= 0)
        ):
            error = "max_rows must be a positive integer"
        elif error is None and max_rows is not None and max_rows > HARD_MAX_ROWS:
            error = f"max_rows must not exceed {HARD_MAX_ROWS}"
        if error is not None:
            findings.append({"index": index, "name": name if isinstance(name, str) else None, "error": error})
            continue
        assert isinstance(name, str)
        seen.add(name)
        if is_certified:
            queries.append(
                Query(
                    name=name,
                    sql="",
                    description=description,
                    max_rows=max_rows,
                    certified={"slug": str(certified_slug), "params": dict(item.get("params") or {})},
                    pin=dict(item["pin"]) if trusted and isinstance(item.get("pin"), dict) else None,
                    lock=item.get("lock"),
                )
            )
            continue
        if is_metric:
            queries.append(
                Query(
                    name=name,
                    sql="",
                    description=description,
                    max_rows=max_rows,
                    metric={
                        "id": str(metric_id),
                        "dimensions": list(item.get("dimensions") or []),
                        "filters": dict(item.get("filters") or {}),
                        "time_range": dict(item.get("time_range") or {}),
                        "grain": item.get("grain"),
                    },
                    pin=dict(item["pin"]) if trusted and isinstance(item.get("pin"), dict) else None,
                    reader_filters=tuple(item.get("reader_filters") or ()),
                    reader_time_range=bool(item.get("reader_time_range")),
                )
            )
            continue
        assert isinstance(sql, str)
        parameters = item.get("parameters")
        queries.append(
            Query(
                name=name,
                sql=sql.strip(),
                description=description,
                max_rows=max_rows,
                parameters=tuple(dict(p) for p in parameters) if isinstance(parameters, list) else (),
                over=OVER_FETCHES if "over" in item else None,
            )
        )
    fetches = _shape_fetches(raw_fetches, items, queries, findings, trusted=trusted)
    if findings and not collect:
        raise InvalidQueries(findings)
    return Manifest(queries=tuple(queries), fetches=fetches), findings


def _over_error(item: dict[str, Any], pinned_kind: bool) -> str | None:
    if item.get("over") != OVER_FETCHES:
        return 'over must be "fetches"'
    if pinned_kind:
        return "over: fetches only applies to a sql query, not to a metric or certified query"
    refused = [key for key in ("parameters", "params", "pin", *_READER_KEYS, *_METRIC_PARAM_KEYS) if key in item]
    if refused:
        return f"{refused[0]} is not supported on a query over fetches"
    return None


def _metric_error(item: dict[str, Any], metric_id: Any, trusted: bool) -> str | None:
    if not isinstance(metric_id, str) or not metric_id.strip() or len(metric_id) > 256:
        return "metric must be a metric id"
    dimensions, filters, time_range, grain = (item.get(k) for k in _METRIC_PARAM_KEYS)
    if dimensions is not None and (not isinstance(dimensions, list) or any(not isinstance(d, str) for d in dimensions)):
        return "dimensions must be a list of names"
    if filters is not None and not isinstance(filters, dict):
        return "filters must be an object"
    if not isinstance(time_range, dict) or not time_range:
        return "time_range is required for a metric query"
    if grain is not None and not isinstance(grain, str):
        return "grain must be a string"
    reader_filters, reader_time_range = (item.get(k) for k in _READER_KEYS)
    if reader_filters is not None and (
        not isinstance(reader_filters, list)
        or len(reader_filters) > MAX_READER_FILTERS
        or any(not isinstance(d, str) for d in reader_filters)
        or len(set(reader_filters)) != len(reader_filters)
    ):
        return f"reader_filters must be a list of at most {MAX_READER_FILTERS} unique dimension names"
    if reader_time_range is not None and not isinstance(reader_time_range, bool):
        return "reader_time_range must be true or false"
    if trusted:
        pin = item.get("pin")
        if not isinstance(pin, dict) or not all(isinstance(pin.get(k), str) and pin[k] for k in _PIN_KEYS):
            return "a stored metric query carries its pin"
    return None


def _certified_error(item: dict[str, Any], slug: Any, trusted: bool) -> str | None:
    if not isinstance(slug, str) or not slug.strip() or len(slug) > 256:
        return "certified_query must be a certified query slug"
    if any(key in item for key in _METRIC_PARAM_KEYS):
        return "dimensions, filters, time_range and grain only apply to a metric query"
    params = item.get("params")
    if params is not None and not isinstance(params, dict):
        return "params must be an object"
    if "lock" in item and (trusted or not isinstance(item["lock"], bool)):
        return "lock must be true or false" if not trusted else "a stored certified query entry carries no lock"
    if trusted:
        pin = item.get("pin")
        if (
            not isinstance(pin, dict)
            or not all(isinstance(pin.get(k), str) and pin[k] for k in _CERTIFIED_PIN_KEYS)
            or not isinstance(pin.get("tables"), list)
        ):
            return "a stored certified query entry carries its pin"
    return None


def _fetch_caps(trusted: bool) -> tuple[int, int]:
    if trusted:
        return HARD_MAX_FETCHES, HARD_MAX_FETCH_PAGES
    from app.instance_config import artifacts_limits

    limits = artifacts_limits()
    fetches = min(max(1, int(limits["max_fetches_per_artifact"])), HARD_MAX_FETCHES)
    pages = min(max(1, int(limits["max_fetch_pages"])), HARD_MAX_FETCH_PAGES)
    return fetches, pages


def fetch_limit_error(manifest: Manifest) -> str | None:
    cap, page_cap = _fetch_caps(False)
    if len(manifest.fetches) > cap:
        return f"an artifact may declare at most {cap} fetches ({len(manifest.fetches)} given)"
    over = next((f for f in manifest.fetches if f.max_pages > page_cap), None)
    if over is not None:
        return f"fetch {over.name} reads up to {over.max_pages} pages; this instance allows at most {page_cap}"
    return None


def _shape_fetches(
    raw: Any, items: list[Any], queries: list[Query], findings: list[dict[str, Any]], *, trusted: bool
) -> tuple[Fetch, ...]:
    item_names = {
        item["name"]: index
        for index, item in enumerate(items)
        if isinstance(item, dict) and isinstance(item.get("name"), str)
    }
    over_queries = [q for q in queries if q.over_fetches]
    if raw is None:
        findings.append(
            {
                "index": 0,
                "name": None,
                "kind": "fetch",
                "error": "fetches must be a list; leave it out when there are none",
            }
        )
        return ()
    if raw is _ABSENT or raw == []:
        for query in over_queries:
            findings.append(
                {
                    "index": item_names.get(query.name),
                    "name": query.name,
                    "error": "over: fetches needs a top-level fetches list in queries.json",
                }
            )
        return ()
    if not isinstance(raw, list):
        raise InvalidQueries([], message="fetches must be a list")
    cap, page_cap = _fetch_caps(trusted)
    if len(raw) > cap:
        raise InvalidQueries([], message=f"an artifact may declare at most {cap} fetches ({len(raw)} given)")
    fetches: list[Fetch] = []
    seen: set[str] = set()
    for index, item in enumerate(raw):
        name = item.get("name") if isinstance(item, dict) else None
        error = _fetch_error(item, page_cap)
        if error is None and name in seen:
            error = "duplicate fetch name"
        elif error is None and name in item_names:
            error = "a fetch and a query may not share a name"
        if error is not None:
            findings.append(
                {"index": index, "name": name if isinstance(name, str) else None, "kind": "fetch", "error": error}
            )
            continue
        assert isinstance(item, dict) and isinstance(name, str)
        seen.add(name)
        fetches.append(_build_fetch(item))
    if not any(isinstance(item, dict) and "over" in item for item in items):
        findings.append(
            {
                "index": 0,
                "name": fetches[0].name if fetches else None,
                "kind": "fetch",
                "error": 'no query reads these fetches; add a sql query with "over": "fetches"',
            }
        )
    return tuple(fetches)


def _fetch_error(item: Any, page_cap: int) -> str | None:
    if not isinstance(item, dict):
        return "each fetch must be an object"
    unknown = sorted(str(key) for key in item if key not in _FETCH_KEYS)
    if unknown:
        return f"{unknown[0]} is not a fetch field"
    name = item.get("name")
    if not isinstance(name, str) or not NAME_RE.fullmatch(name):
        return "name must match ^[a-z][a-z0-9_]{0,63}$"
    source = item.get("source")
    if not isinstance(source, str) or not SOURCE_RE.fullmatch(source):
        return "source must be the name of an MCP source"
    tool = item.get("tool")
    if not isinstance(tool, str) or not TOOL_RE.fullmatch(tool):
        return "tool must be the name of a tool of that source"
    arguments = item.get("arguments", {})
    if not isinstance(arguments, dict):
        return "arguments must be an object"
    error = arguments_error(arguments)
    if error is not None:
        return error
    rows_path = item.get("rows_path")
    if not isinstance(rows_path, str) or not PATH_RE.fullmatch(rows_path):
        return "rows_path is required: the dotted path to the list of rows in the tool's result, such as items"
    columns = item.get("columns")
    if not isinstance(columns, list) or not 1 <= len(columns) <= MAX_FETCH_COLUMNS:
        return f"columns must be a list of 1 to {MAX_FETCH_COLUMNS} declared columns"
    names: set[str] = set()
    for column in columns:
        error = _column_error(column)
        if error is None and column["name"] in names:
            error = f"duplicate column name {column['name']}"
        if error is not None:
            return error
        names.add(column["name"])
    key_column = item.get("key_column")
    if "key_column" in item:
        error = _key_column_error(key_column, names)
        if error is not None:
            return error
    if "incomplete_path" in item and (
        not isinstance(item["incomplete_path"], str) or not PATH_RE.fullmatch(item["incomplete_path"])
    ):
        return "incomplete_path must be a dotted path to a true/false value in the tool's result"
    if "missing_rows_are_empty" in item and not isinstance(item["missing_rows_are_empty"], bool):
        return "missing_rows_are_empty must be true or false"
    if "paging" in item:
        error = _paging_error(item["paging"], arguments)
        if error is not None:
            return error
    if "max_pages" in item:
        pages = item["max_pages"]
        if isinstance(pages, bool) or not isinstance(pages, int) or not 1 <= pages <= page_cap:
            return f"max_pages must be an integer from 1 to {page_cap}"
        if "paging" not in item and pages != 1:
            return "max_pages above 1 needs paging"
    elif "paging" in item:
        return "max_pages is required with paging"
    row_names = names if key_column is None else names | {key_column}
    if "dedupe_on" in item and (not isinstance(item["dedupe_on"], str) or item["dedupe_on"] not in row_names):
        if key_column is not None:
            return "dedupe_on must name one of the declared columns or the key_column"
        return "dedupe_on must name one of the declared columns"
    return None


def _key_column_error(key_column: Any, names: set[str]) -> str | None:
    if not isinstance(key_column, str) or not NAME_RE.fullmatch(key_column):
        return "key_column must match ^[a-z][a-z0-9_]{0,63}$"
    if key_column in names:
        return f"key_column {key_column} is also a declared column name"
    if len(names) + 1 > MAX_FETCH_COLUMNS:
        return f"the declared columns and key_column must be at most {MAX_FETCH_COLUMNS} columns"
    return None


def decimal_type(column_type: Any) -> tuple[int, int] | None:
    match = DECIMAL_TYPE_RE.fullmatch(column_type) if isinstance(column_type, str) else None
    if match is None:
        return None
    precision, scale = int(match[1]), int(match[2])
    if precision > MAX_DECIMAL_PRECISION or scale > precision:
        return None
    return precision, scale


def is_fetch_column_type(column_type: Any) -> bool:
    return (isinstance(column_type, str) and column_type in FETCH_COLUMN_TYPES) or decimal_type(column_type) is not None


def _column_error(column: Any) -> str | None:
    if not isinstance(column, dict):
        return "each column must be an object with name, path and type"
    unknown = sorted(str(key) for key in column if key not in _COLUMN_KEYS)
    if unknown:
        return f"{unknown[0]} is not a column field"
    name = column.get("name")
    if not isinstance(name, str) or not NAME_RE.fullmatch(name):
        return "a column name must match ^[a-z][a-z0-9_]{0,63}$"
    path = column.get("path")
    if not isinstance(path, str) or not PATH_RE.fullmatch(path):
        return f"column {name} needs a path: the dotted path to its value inside a row, such as user.login"
    if not is_fetch_column_type(column.get("type")):
        return (
            f"column {name} type must be one of {', '.join(FETCH_COLUMN_TYPES)}, or DECIMAL(p,s) "
            f"with 1 <= p <= {MAX_DECIMAL_PRECISION} and 0 <= s <= p, written without spaces"
        )
    if "required" in column and not isinstance(column["required"], bool):
        return f"column {name} required must be true or false"
    return None


def _paging_error(paging: Any, arguments: dict[str, Any]) -> str | None:
    if not isinstance(paging, dict):
        return "paging must be an object"
    if "cursor_arg" in paging and "page_arg" in paging:
        return "paging is either cursor paging (cursor_arg) or page paging (page_arg), not both"
    if "cursor_arg" in paging:
        unknown = sorted(str(key) for key in paging if key not in _CURSOR_KEYS)
        if unknown:
            return f"paging.{unknown[0]} is not a cursor paging field"
        if not isinstance(paging["cursor_arg"], str) or not ARG_NAME_RE.fullmatch(paging["cursor_arg"]):
            return "paging.cursor_arg must name the argument that carries the cursor"
        if paging["cursor_arg"] in arguments:
            return "paging.cursor_arg is set by Agnes on each page; leave it out of arguments"
        cursor_path = paging.get("next_cursor_path")
        if not isinstance(cursor_path, str) or not PATH_RE.fullmatch(cursor_path):
            return "paging.next_cursor_path must be the dotted path to the next cursor in the tool's result"
        if "has_more_path" in paging and (
            not isinstance(paging["has_more_path"], str) or not PATH_RE.fullmatch(paging["has_more_path"])
        ):
            return "paging.has_more_path must be the dotted path to a true/false value in the tool's result"
        return None
    if "page_arg" in paging:
        unknown = sorted(str(key) for key in paging if key not in _PAGE_KEYS)
        if unknown:
            return f"paging.{unknown[0]} is not a page paging field"
        page_arg, per_page_arg = paging["page_arg"], paging.get("per_page_arg")
        if not isinstance(page_arg, str) or not ARG_NAME_RE.fullmatch(page_arg):
            return "paging.page_arg must name the argument that carries the page number"
        if page_arg in arguments:
            return "paging.page_arg is set by Agnes on each page; leave it out of arguments"
        if not isinstance(per_page_arg, str) or not ARG_NAME_RE.fullmatch(per_page_arg) or per_page_arg == page_arg:
            return "paging.per_page_arg must name the argument that holds the page size"
        size = arguments.get(per_page_arg)
        if isinstance(size, bool) or not isinstance(size, int) or size <= 0:
            return f"paging.per_page_arg names {per_page_arg}, which must be a positive integer in arguments"
        start = paging.get("start", 1)
        if isinstance(start, bool) or not isinstance(start, int) or not 0 <= start <= MAX_PAGE_START:
            return f"paging.start must be an integer from 0 to {MAX_PAGE_START}"
        if "total_path" in paging and (
            not isinstance(paging["total_path"], str) or not PATH_RE.fullmatch(paging["total_path"])
        ):
            return "paging.total_path must be the dotted path to the total row count in the tool's result"
        return None
    return "paging needs cursor_arg (cursor paging) or page_arg (page paging)"


def _build_fetch(item: dict[str, Any]) -> Fetch:
    paging = item.get("paging")
    canonical_paging: dict[str, Any] | None = None
    if isinstance(paging, dict) and "cursor_arg" in paging:
        canonical_paging = {"cursor_arg": paging["cursor_arg"], "next_cursor_path": paging["next_cursor_path"]}
        if "has_more_path" in paging:
            canonical_paging["has_more_path"] = paging["has_more_path"]
    elif isinstance(paging, dict):
        canonical_paging = {
            "page_arg": paging["page_arg"],
            "per_page_arg": paging["per_page_arg"],
            "start": paging.get("start", 1),
        }
        if "total_path" in paging:
            canonical_paging["total_path"] = paging["total_path"]
    return Fetch(
        name=item["name"],
        source=item["source"],
        tool=item["tool"],
        arguments=json.loads(json.dumps(item.get("arguments", {}), allow_nan=False)),
        rows_path=item["rows_path"],
        columns=tuple(
            {"name": c["name"], "path": c["path"], "type": c["type"], "required": bool(c.get("required", False))}
            for c in item["columns"]
        ),
        max_pages=int(item.get("max_pages", 1)),
        paging=canonical_paging,
        incomplete_path=item.get("incomplete_path"),
        dedupe_on=item.get("dedupe_on"),
        missing_rows_are_empty=item.get("missing_rows_are_empty") is True,
        key_column=item.get("key_column"),
    )


def arguments_error(arguments: Any) -> str | None:
    if not isinstance(arguments, dict):
        return "arguments must be an object"
    try:
        encoded = json.dumps(arguments, allow_nan=False, sort_keys=True, separators=(",", ":"))
    except (TypeError, ValueError):
        return "arguments must be plain JSON values (no NaN or Infinity)"
    if len(encoded.encode("utf-8")) > MAX_ARGUMENTS_BYTES:
        return f"arguments are larger than {MAX_ARGUMENTS_BYTES} bytes"
    reserved = next((key for key in arguments if not isinstance(key, str) or key.startswith("$")), None)
    if reserved is not None:
        return f"{reserved} is reserved: arguments is an object of named arguments, and only an argument's value may be a $ marker"
    return _template_error(arguments, 0)


def _template_error(value: Any, depth: int) -> str | None:
    if depth > MAX_ARGUMENTS_DEPTH:
        return f"arguments are nested deeper than {MAX_ARGUMENTS_DEPTH} levels"
    if isinstance(value, dict):
        reserved = [key for key in value if not isinstance(key, str) or key.startswith("$")]
        if reserved:
            key = reserved[0]
            if len(value) != 1 or key not in (RELATIVE_DATE, CONCAT):
                return (
                    f"{key} is reserved: only a value that is exactly "
                    '{"$relative_date": ...} or {"$concat": [...]} may use a $ key'
                )
            return _relative_date_error(value[key]) if key == RELATIVE_DATE else _concat_error(value[key])
        for item in value.values():
            error = _template_error(item, depth + 1)
            if error is not None:
                return error
        return None
    if isinstance(value, list):
        for item in value:
            error = _template_error(item, depth + 1)
            if error is not None:
                return error
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return "arguments must be plain JSON values (no NaN or Infinity)"
    if value is None or isinstance(value, (str, int, float, bool)):
        return None
    return "arguments must be plain JSON values"


def _relative_date_error(spec: Any) -> str | None:
    usage = '$relative_date takes "today" or {"days_ago": N}, with an optional "format": "date" or "datetime"'
    if spec == "today":
        return None
    if not isinstance(spec, dict) or "days_ago" not in spec or any(k not in ("days_ago", "format") for k in spec):
        return usage
    days = spec["days_ago"]
    if type(days) is not int or not 0 <= days <= MAX_DAYS_AGO:
        return f"$relative_date days_ago must be an integer from 0 to {MAX_DAYS_AGO}"
    if "format" in spec and spec["format"] not in ("date", "datetime"):
        return usage
    return None


def _concat_error(parts: Any) -> str | None:
    if not isinstance(parts, list) or not 1 <= len(parts) <= MAX_CONCAT_PARTS:
        return f"$concat takes a list of 1 to {MAX_CONCAT_PARTS} parts"
    length = 0
    for part in parts:
        if isinstance(part, str):
            length += len(part)
        elif isinstance(part, dict) and list(part) == [RELATIVE_DATE]:
            error = _relative_date_error(part[RELATIVE_DATE])
            if error is not None:
                return error
            spec = part[RELATIVE_DATE]
            length += 20 if isinstance(spec, dict) and spec.get("format") == "datetime" else 10
        else:
            return "$concat parts must be strings or $relative_date markers"
    if length > MAX_CONCAT_CHARS:
        return f"$concat makes a value longer than {MAX_CONCAT_CHARS} characters"
    return None


def resolve_fetch_arguments(arguments: Any, day: date) -> dict[str, Any]:
    error = arguments_error(arguments)
    if error is not None:
        raise ValueError(error)
    return _resolve_template(arguments, day)


def _resolve_template(value: Any, day: date) -> Any:
    if isinstance(value, dict):
        if list(value) == [RELATIVE_DATE]:
            return _relative_date(value[RELATIVE_DATE], day)
        if list(value) == [CONCAT]:
            return "".join(
                part if isinstance(part, str) else _relative_date(part[RELATIVE_DATE], day) for part in value[CONCAT]
            )
        return {key: _resolve_template(item, day) for key, item in value.items()}
    if isinstance(value, list):
        return [_resolve_template(item, day) for item in value]
    return value


def _relative_date(spec: Any, day: date) -> str:
    offset = 0 if spec == "today" else int(spec["days_ago"])
    target = (day - timedelta(days=offset)).isoformat()
    if isinstance(spec, dict) and spec.get("format") == "datetime":
        return f"{target}T00:00:00Z"
    return target


def _fetch_reference_error(sql: str, fetch_names: list[str]) -> str | None:
    from src.sql_gate import Refusal
    from src.sql_gate.parse import parse_sql
    from src.sql_length import max_inspected_sql_bytes

    parsed = parse_sql(sql, max_bytes=max_inspected_sql_bytes())
    if isinstance(parsed, Refusal):
        return parsed.message
    allowed = ", ".join(sorted(fetch_names)) or "none"
    if parsed.catalog_listing:
        return f"a query over fetches reads only this artifact's fetches ({allowed})"
    table_function = next((f.name for f in parsed.functions if f.kind == "table"), None)
    if table_function is not None:
        return f"{table_function}() is a table function; a query over fetches reads only this artifact's fetches ({allowed})"
    for relation in parsed.relations:
        if relation.catalog or relation.schema or relation.name not in fetch_names:
            return f"{relation.written} is not a fetch of this artifact; a query over fetches reads only ({allowed})"
    return None


# ----------------------------------------------------------------------
# SQL


def _sql_error(sql: str) -> str | None:
    """The route's guard, then ours. ``None`` when the statement is allowed."""
    from fastapi import HTTPException

    from app.api.query import _assert_select_only, _mask_sql_for_guard

    lowered = sql.strip().lower()
    try:
        _assert_select_only(lowered)
    except HTTPException as exc:
        return str(exc.detail)
    masked = _mask_sql_for_guard(lowered, mask_comments=False)
    for pattern, message in _REFUSED_PATTERNS:
        if pattern.search(masked):
            return message
    return None


_VERDICT_CACHE_SIZE = 1024
_SQL_ERROR_CACHE: LRUCache = LRUCache(maxsize=_VERDICT_CACHE_SIZE)
_REMOTE_REFERENCE_CACHE: LRUCache = LRUCache(maxsize=_VERDICT_CACHE_SIZE)
_CACHE_LOCK = threading.Lock()
_IN_FLIGHT: dict[tuple, threading.Lock] = {}


def _memoized_allowance(cache: LRUCache, key: tuple, compute: Any) -> str | None:
    flight_key = (id(cache), key)
    with _CACHE_LOCK:
        if key in cache:
            return None
        key_lock = _IN_FLIGHT.setdefault(flight_key, threading.Lock())
    with key_lock:
        with _CACHE_LOCK:
            if key in cache:
                return None
        try:
            verdict = compute()
        finally:
            with _CACHE_LOCK:
                _IN_FLIGHT.pop(flight_key, None)
        if verdict is None:
            with _CACHE_LOCK:
                cache[key] = True
    return verdict


def _rows_fingerprint(rows: list[dict[str, Any]]) -> str:
    canonical = sorted(json.dumps(row, sort_keys=True, default=str) for row in rows)
    return hashlib.sha256("\n".join(canonical).encode("utf-8")).hexdigest()


def remote_catalog_snapshot(catalog: Any) -> tuple[list[dict[str, Any]], str]:
    rows = [dict(row) for row in _remote_rows(catalog)]
    return rows, _rows_fingerprint(rows)


def _remote_rows(catalog: Any) -> list[dict[str, Any]]:
    rows = catalog.list_all() if hasattr(catalog, "list_all") else (catalog or [])
    return [row for row in rows if isinstance(row, dict) and str(row.get("query_mode") or "").lower() == "remote"]


def _remote_reference(sql: str, remote_rows: list[dict[str, Any]]) -> str | None:
    """Why this statement would execute on a remote engine, or ``None``.

    Built from the query path's own detectors, not a look-alike, so the
    opt-out covers every syntax ``run_catalog_query`` would send to a
    warehouse:

    - a remote row's registry id (the route's reference test);
    - a remote row's display name or registered physical path, per engine
      (``src.remote_engines`` — what decides which engine runs a statement);
    - ANY direct warehouse path — ``bq.``/``dbx.`` (every registered engine's
      prefix), the ``sf.``/``kbc.`` attached catalogs, and a full backtick
      BigQuery path — registered or not. The query path registry-gates these
      rather than refusing them, so a registered one runs remotely; refusing
      the shape outright here fails closed without a second copy of that
      gate, and an unregistered one would be refused at execution anyway.
    """
    from app.api.query import _BACKTICK_FULL_PATH, KBC_PATH, SF_PATH, _dependency_reading
    from src.remote_engines import (
        mask_backticks,
        qualified_path_re,
        referenced_remote_rows_among,
        registered_engines,
    )

    stripped = sql.strip()
    lowered = stripped.lower()
    references, _qualified = _dependency_reading(stripped, lowered)
    named = sorted(str(r["id"]) for r in remote_rows if r.get("id") and references(str(r["id"]).lower()))
    if named:
        return f"{named[0]} is a remote table"

    engines = {spec.source_type: spec for spec in registered_engines()}
    for source_type, hits in referenced_remote_rows_among(stripped, lowered, remote_rows).items():
        names = sorted(str(h.get("name") or h.get("id")) for h in hits if h.get("name") or h.get("id"))
        label = engines[source_type].label if source_type in engines else source_type
        if names:
            return f"{names[0]} is a remote {label} table"
        return f"this query addresses {label} directly"

    masked = mask_backticks(stripped)
    direct = [qualified_path_re(spec.path_prefix) for spec in engines.values()] + [SF_PATH, KBC_PATH]
    for pattern in direct:
        match = pattern.search(masked)
        if match:
            return f"{match.group(0).strip()} is a direct warehouse path, which runs remotely"
    match = _BACKTICK_FULL_PATH.search(stripped)
    if match:
        return f"{match.group(0)} is a direct BigQuery path, which runs remotely"
    return None
