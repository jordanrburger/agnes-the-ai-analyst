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
import re
import threading
from dataclasses import dataclass
from typing import Any

from cachetools import LRUCache

from src.artifacts.errors import ArtifactError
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

#: Per-query row ceiling. The default applies when the author names none;
#: the hard cap is the most any artifact may ask for regardless of what the
#: bundle says.
DEFAULT_MAX_ROWS = 5_000
HARD_MAX_ROWS = 50_000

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


@dataclass(frozen=True, slots=True)
class Query:
    name: str
    sql: str
    description: str | None
    max_rows: int

    def as_dict(self) -> dict[str, Any]:
        return {"name": self.name, "sql": self.sql, "description": self.description, "max_rows": self.max_rows}


@dataclass(frozen=True, slots=True)
class Manifest:
    queries: tuple[Query, ...]

    def as_dict(self) -> dict[str, Any]:
        return {"schema": SCHEMA_VERSION, "queries": [q.as_dict() for q in self.queries]}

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


def parse_manifest(raw: Any) -> Manifest:
    """Rebuild a manifest from already-validated JSON (the stored object).

    Deliberately NOT a re-validation: the stored bytes were validated when
    they were published, and the execution-time re-check is
    :func:`validate_manifest`, which the runner calls with the CURRENT
    catalog and settings. Splitting the two is what lets the re-check see a
    table that turned remote after publish.
    """
    return _shape(raw)[0]


def validate_manifest(raw: Any, *, remote_allowed: bool, catalog: Any) -> Manifest:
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
    manifest, findings = _shape(raw, collect=True)
    if findings:
        raise InvalidQueries(findings)

    remote_rows = _remote_rows(catalog) if not remote_allowed else []
    sql_limit = max_sql_bytes()
    rows_fingerprint = _rows_fingerprint(remote_rows)
    for index, query in enumerate(manifest.queries):
        error = _memoized_allowance(_SQL_ERROR_CACHE, (query.sql, sql_limit), lambda sql=query.sql: _sql_error(sql))
        if error is None and not remote_allowed:
            remote = _memoized_allowance(
                _REMOTE_REFERENCE_CACHE,
                (query.sql, rows_fingerprint),
                lambda sql=query.sql: _remote_reference(sql, remote_rows),
            )
            if remote is not None:
                error = f"{remote}; turn on 'allow remote tables' in the artifact's data settings to query it"
        if error is not None:
            findings.append({"index": index, "name": query.name, "error": error})
    if findings:
        raise InvalidQueries(findings)
    return manifest


# ----------------------------------------------------------------------
# shape


def _shape(raw: Any, *, collect: bool = False) -> tuple[Manifest, list[dict[str, Any]]]:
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
    if isinstance(raw, list):
        items: Any = raw
    elif isinstance(raw, dict):
        schema = raw.get("schema", SCHEMA_VERSION)
        if schema != SCHEMA_VERSION:
            raise InvalidQueries(
                [], message=f"queries.json schema {schema!r} is not supported (expected {SCHEMA_VERSION})"
            )
        items = raw.get("queries") or []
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
        max_rows = item.get("max_rows", DEFAULT_MAX_ROWS)
        error: str | None = None
        if not isinstance(name, str) or not NAME_RE.match(name):
            error = "name must match ^[a-z][a-z0-9_]{0,63}$"
        elif name in seen:
            error = "duplicate query name"
        elif not isinstance(sql, str) or not sql.strip():
            error = "sql must be a non-empty string"
        elif len(sql) > MAX_SQL_CHARS:
            error = f"sql is longer than {MAX_SQL_CHARS} characters"
        elif description is not None and not isinstance(description, str):
            error = "description must be a string"
        elif isinstance(description, str) and len(description) > MAX_DESCRIPTION_CHARS:
            error = f"description is longer than {MAX_DESCRIPTION_CHARS} characters"
        elif isinstance(max_rows, bool) or not isinstance(max_rows, int) or max_rows <= 0:
            error = "max_rows must be a positive integer"
        elif max_rows > HARD_MAX_ROWS:
            error = f"max_rows must not exceed {HARD_MAX_ROWS}"
        if error is not None:
            findings.append({"index": index, "name": name if isinstance(name, str) else None, "error": error})
            continue
        assert isinstance(name, str) and isinstance(sql, str)  # narrowed by the checks above
        seen.add(name)
        queries.append(Query(name=name, sql=sql.strip(), description=description, max_rows=int(max_rows)))
    if findings and not collect:
        raise InvalidQueries(findings)
    return Manifest(queries=tuple(queries)), findings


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

    Matching is textual, so a name inside a literal over-matches: refusing a
    statement the author can rewrite beats running one on a warehouse the
    artifact opted out of.
    """
    from app.api.query import _BACKTICK_FULL_PATH, KBC_PATH, SF_PATH, _sql_reference_test
    from src.remote_engines import (
        mask_backticks,
        qualified_path_re,
        referenced_remote_rows_among,
        registered_engines,
    )

    stripped = sql.strip()
    lowered = stripped.lower()
    references = _sql_reference_test(lowered)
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
