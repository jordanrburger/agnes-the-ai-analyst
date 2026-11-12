"""Pure schema/naming primitives for app-owned tables (hosted data apps write-back).

No filesystem, network, or DuckDB I/O in this module — that lives in
`src/data_apps/tables_store.py`. This module is the shared vocabulary the
service layer, the REST handlers, the CLI, and MCP all code against: name
regexes, the column-type allowlist, and the pure schema/row validators. It
holds no opinion about how a table is stored, only about what shape a
declaration or a batch of rows is allowed to have.

See the plan's "Schema contract" section for the full contract this
implements: columns are `1..max_columns`, additive-only evolution (a type
change or a column removal is a conflict, never silently applied), and a
fixed type allowlist so only a known-safe canonical string is ever
interpolated into DDL — names always go through `src.sql_ident.quote_ident`
instead.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
from collections.abc import Awaitable, Callable

from src.identifier_validation import is_safe_identifier

#: Reasonable size bounds on a `data_package_ids` declaration (issue #2554
#: hardening, Devin Review on #2599) — every id is interpolated verbatim into
#: API responses, MCP tool results, and `_guard_data_app_broad_share`'s hint
#: string, so an unbounded list or an unbounded single id is a real
#: (if minor) resource/readability risk with no legitimate use case beyond
#: these caps. Shared by the Pydantic field constraint
#: (`app/api/data_apps.py::PatchDataAppRequest.data_package_ids`) and this
#: module's own `parse_data_package_ids`, so the two write paths can't drift.
MAX_DATA_PACKAGE_IDS = 50
MAX_DATA_PACKAGE_ID_LENGTH = 200

__all__ = [
    "MAX_DATA_PACKAGE_IDS",
    "MAX_DATA_PACKAGE_ID_LENGTH",
    "SYSTEM_COLUMNS",
    "SchemaConflict",
    "SchemaError",
    "await_declaration",
    "diff_schema",
    "idempotency_part_tag",
    "parse_data_package_ids",
    "parse_tables_file",
    "payload_size_bytes",
    "source_name_for",
    "validate_idempotency_key",
    "validate_rows",
    "validate_schema",
    "validate_table_name",
    "view_name_for",
    "wait_for_declaration",
]

# Table name: no leading `_` by construction (must start with a letter).
TABLE_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,40}$")

# Column name: same shape, one char longer body budget. Leading `_` is
# rejected up front by `_check_column_name` with the more specific
# `reserved_column` code before this regex is even consulted, since a
# `_`-prefixed name never matches it anyway (it wouldn't parse as a friendly
# "reserved" complaint otherwise — see that function).
COLUMN_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,62}$")

# The three server-injected columns every declared table carries in addition
# to its own columns. Never user-settable — `reserved_column` blocks any
# declaration or row payload that tries to name one of these itself.
SYSTEM_COLUMNS: tuple[tuple[str, str], ...] = (
    ("_submission_id", "UUID"),
    ("_submitted_at", "TIMESTAMPTZ"),
    ("_submitted_by", "VARCHAR"),
)

# Exact-match scalar types. `DECIMAL(p,s)` is handled separately since it is
# parameterized. Order here is cosmetic only (used nowhere but as a set).
_SCALAR_TYPES = frozenset(
    {"BOOLEAN", "INTEGER", "BIGINT", "DOUBLE", "VARCHAR", "DATE", "TIMESTAMP", "TIMESTAMPTZ", "UUID"}
)

_DECIMAL_SHAPE_RE = re.compile(r"^DECIMAL\((.+)\)$")

# Client-chosen idempotency key for an append (`POST .../rows` body field
# `idempotency_key`): opaque, bounded, filename-safe characters only — it is
# never used verbatim on disk (see `idempotency_part_tag`), the charset just
# keeps the key printable in audit/error output.
IDEMPOTENCY_KEY_RE = re.compile(r"^[A-Za-z0-9._:@-]{1,128}$")


class SchemaError(Exception):
    """A declaration or row payload violated the schema contract.

    `code` is a stable, machine-matchable string (rendered by REST/CLI/MCP
    per the plan's error-code list); `detail` is a small dict naming the
    offending field so a retry has something concrete to fix. Never carries
    a raw user-supplied VALUE in `detail` for row-validation failures — only
    the row index and column name, per the "never echo the value" rule that
    also governs `tables_store.RowCastError`.
    """

    def __init__(self, code: str, detail: dict | None = None) -> None:
        self.code = code
        self.detail = detail or {}
        super().__init__(f"{code}: {self.detail}")


class SchemaConflict(Exception):
    """`diff_schema` found a non-additive change: a type change or a removal.

    Both lists are populated from the SAME comparison pass; either or both
    may be non-empty. Never raised for a purely additive diff (new columns
    only) or an identical schema (that returns `[]` instead).
    """

    def __init__(self, conflicts: list[dict], removals: list[str]) -> None:
        self.conflicts = conflicts
        self.removals = removals
        super().__init__(f"schema_incompatible conflicts={conflicts} removals={removals}")


def _normalize_type(raw_type: object) -> str:
    if not isinstance(raw_type, str) or not raw_type.strip():
        raise SchemaError("unsupported_type", {"type": raw_type})
    return re.sub(r"\s+", "", raw_type).upper()


def _validate_type(raw_type: object) -> str:
    """Validate and canonicalize a declared column type.

    Returns the canonical string — the ONLY thing ever interpolated into
    DDL for this column's type. Whitespace is stripped and the whole thing
    upper-cased before comparison, so `" decimal( 10 , 2 ) "` canonicalizes
    to `DECIMAL(10,2)` exactly like the tight form does.
    """
    t = _normalize_type(raw_type)
    if t in _SCALAR_TYPES:
        return t
    m = _DECIMAL_SHAPE_RE.match(t)
    if m:
        parts = m.group(1).split(",")
        if len(parts) == 2 and all(p.lstrip("-").isdigit() for p in parts):
            precision, scale = int(parts[0]), int(parts[1])
            if 1 <= precision <= 38 and 0 <= scale <= precision:
                return f"DECIMAL({precision},{scale})"
        raise SchemaError("invalid_decimal", {"type": raw_type})
    raise SchemaError("unsupported_type", {"type": raw_type})


def _check_column_name(name: object) -> str:
    if not isinstance(name, str) or not name:
        raise SchemaError("invalid_column_name", {"name": name})
    if name.startswith("_"):
        # More specific than the regex rejection below: every reserved name
        # (declared columns AND system columns) starts with `_`, and this
        # code tells the caller WHY, rather than a bare "doesn't match the
        # pattern" that would be equally true of `"1abc"`.
        raise SchemaError("reserved_column", {"name": name})
    if not COLUMN_NAME_RE.match(name):
        raise SchemaError("invalid_column_name", {"name": name})
    return name


def validate_table_name(table: str) -> str:
    """Validate a table name. Returns it unchanged (already canonical — the
    regex forbids anything a canonicalization step would otherwise fix)."""
    if not isinstance(table, str) or not TABLE_NAME_RE.match(table):
        raise SchemaError("invalid_table_name", {"name": table})
    return table


def validate_schema(
    columns: list[dict], primary_key: list[str] | None, *, max_columns: int
) -> tuple[list[dict], list[str] | None]:
    """Validate a declaration's `columns` + `primary_key`.

    Returns `([{"name", "type"}], primary_key_or_None)` in canonical form —
    the same shape callers should persist and diff against on the next
    declaration. Raises `SchemaError` for any violation; see the module and
    function docstrings for the exact codes.
    """
    # Shape checks first: a declaration is untrusted JSON (REST body or a repo
    # file), so a scalar or object where a list belongs must be a typed
    # `SchemaError` the caller can report per table — never a `TypeError`
    # that aborts the whole `tables.json` apply.
    if not isinstance(columns, list):
        raise SchemaError("invalid_columns", {"type": type(columns).__name__})
    if primary_key is not None and (
        not isinstance(primary_key, list) or any(not isinstance(k, str) for k in primary_key)
    ):
        raise SchemaError("invalid_primary_key", {"type": type(primary_key).__name__})
    if not columns:
        raise SchemaError("no_columns", {})
    if len(columns) > max_columns:
        raise SchemaError("too_many_columns", {"max": max_columns, "count": len(columns)})

    seen: set[str] = set()
    canonical: list[dict] = []
    for col in columns:
        if not isinstance(col, dict) or "name" not in col or "type" not in col:
            raise SchemaError("invalid_column_name", {"column": col})
        name = _check_column_name(col["name"])
        if name in seen:
            raise SchemaError("duplicate_column", {"name": name})
        seen.add(name)
        canonical.append({"name": name, "type": _validate_type(col["type"])})

    pk: list[str] | None = None
    if primary_key:
        names = {c["name"] for c in canonical}
        seen_keys: set[str] = set()
        for key in primary_key:
            if key not in names:
                raise SchemaError("primary_key_not_in_columns", {"key": key})
            if key in seen_keys:
                # Informational metadata or not, `["email", "email"]` would be
                # stored verbatim and mislead every "current state" query
                # generated from it.
                raise SchemaError("duplicate_primary_key", {"key": key})
            seen_keys.add(key)
        pk = list(primary_key)

    return canonical, pk


def diff_schema(existing: list[dict], requested: list[dict]) -> list[dict]:
    """Diff two canonical column lists. Returns the ADDED columns only.

    Evolution is additive-only: a type change on a shared column, or a
    column present in `existing` but missing from `requested`, raises
    `SchemaConflict` instead of returning. An identical schema returns `[]`.
    """
    existing_types = {c["name"]: c["type"] for c in existing}
    requested_by_name = {c["name"]: c["type"] for c in requested}

    conflicts = [
        {"name": name, "existing_type": existing_types[name], "requested_type": requested_by_name[name]}
        for name in existing_types
        if name in requested_by_name and requested_by_name[name] != existing_types[name]
    ]
    removals = [name for name in existing_types if name not in requested_by_name]
    if conflicts or removals:
        raise SchemaConflict(conflicts, removals)

    return [c for c in requested if c["name"] not in existing_types]


def view_name_for(app_slug: str, table: str) -> str:
    """The master-view / registry-id name for `table` inside app `app_slug`.

    Slugs never contain `_` (`src/data_apps/spec.py::SLUG_RE`), so replacing
    `-` with `_` and prefixing `app_` is injective across slugs — no two
    distinct slugs can collide on the same view name.
    """
    view = f"app_{app_slug.replace('-', '_')}_{table}"
    if len(view) > 64:
        raise SchemaError("table_id_too_long", {"max": 64, "over_by": len(view) - 64})
    return view


def source_name_for(app_id: str) -> str:
    """The extract-source directory name for app `app_id` (`app_<uuid12>`)."""
    if not is_safe_identifier(app_id):
        raise SchemaError("invalid_app_id", {"app_id": app_id})
    return f"data_app_{app_id}"


TABLES_FILE_EXPECTED_SHAPE = (
    '{"tables": {"<table>": {"columns": [{"name": "...", "type": "..."}], "primary_key": ["..."]}}}'
)


def parse_tables_file(raw: str, *, max_bytes: int = 262144) -> dict[str, dict]:
    """Parse an `agnes-config/tables.json` blob's outer shape.

    Returns `{"<table>": <declaration>}` — the raw, per-table declaration
    objects, UNVALIDATED beyond "each is an object". The caller runs each
    one through `validate_schema` individually, the same as a REST-declared
    table, so a single malformed table in the file cannot invalidate the
    others before the caller even gets a chance to apply-per-table (soft
    fail semantics live in the deploy hook, not here).
    """
    if not isinstance(raw, str):
        raise SchemaError("tables_file_invalid_json", {})
    if len(raw.encode("utf-8")) > max_bytes:
        raise SchemaError("tables_file_too_large", {"max_bytes": max_bytes})
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise SchemaError("tables_file_invalid_json", {"error": str(exc)}) from exc

    if not isinstance(data, dict) or not isinstance(data.get("tables"), dict):
        raise SchemaError("tables_file_invalid_shape", {"expected": TABLES_FILE_EXPECTED_SHAPE})

    tables = data["tables"]
    for name, decl in tables.items():
        if not isinstance(name, str) or not isinstance(decl, dict):
            raise SchemaError("tables_file_invalid_shape", {"table": name, "expected": TABLES_FILE_EXPECTED_SHAPE})
    return tables


def parse_data_package_ids(raw: str, *, max_bytes: int = 262144) -> list[str] | None:
    """Parse the optional top-level `data_packages` key of an
    `agnes-config/tables.json` blob — the data package(s) declared as what a
    hosted app is built on (issue #2554).

    Returns `None` when the key is absent: a deploy whose file doesn't
    mention `data_packages` at all leaves the app's already-recorded
    declaration untouched, rather than silently clearing it. An explicit
    empty list (`"data_packages": []`) is a real value — the app declares no
    package — and comes back as `[]`, not `None`.

    Raises `SchemaError("tables_file_invalid_shape", ...)` when the key is
    present but not a list of strings, longer than `MAX_DATA_PACKAGE_IDS`, or
    contains an id longer than `MAX_DATA_PACKAGE_ID_LENGTH` — same code
    `parse_tables_file` uses for the outer shape, so a caller that already
    handles that one error handles this too.

    Every ID is returned exactly as written — validating that an ID
    actually resolves to a data package is the caller's job (declarative
    metadata, not enforcement; see `src/data_apps/packages.py`).
    """
    if not isinstance(raw, str):
        raise SchemaError("tables_file_invalid_json", {})
    if len(raw.encode("utf-8")) > max_bytes:
        raise SchemaError("tables_file_too_large", {"max_bytes": max_bytes})
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise SchemaError("tables_file_invalid_json", {"error": str(exc)}) from exc
    if not isinstance(data, dict):
        raise SchemaError("tables_file_invalid_shape", {})
    if "data_packages" not in data:
        return None
    value = data["data_packages"]
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise SchemaError("tables_file_invalid_shape", {"field": "data_packages"})
    if len(value) > MAX_DATA_PACKAGE_IDS:
        raise SchemaError(
            "tables_file_invalid_shape",
            {"field": "data_packages", "max": MAX_DATA_PACKAGE_IDS, "count": len(value)},
        )
    for v in value:
        if len(v) > MAX_DATA_PACKAGE_ID_LENGTH:
            raise SchemaError(
                "tables_file_invalid_shape",
                {"field": "data_packages", "max_length": MAX_DATA_PACKAGE_ID_LENGTH},
            )
    return value


def validate_idempotency_key(key: object) -> str | None:
    """Validate an optional client idempotency key for an append. `None` (absent)
    passes through; anything else must be a string matching
    `IDEMPOTENCY_KEY_RE` or the typed `invalid_idempotency_key` is raised."""
    if key is None:
        return None
    if not isinstance(key, str) or not IDEMPOTENCY_KEY_RE.match(key):
        raise SchemaError("invalid_idempotency_key", {"max_length": 128})
    return key


def idempotency_part_tag(key: str) -> str:
    """The filename tag a keyed append's parquet part carries in place of the
    random `uuid8` suffix: `k` + 16 hex chars of SHA-256(key). Deterministic
    per (table, key), never the raw key, and shaped so it can never collide
    with a random suffix (8 hex) or be mistaken for one."""
    return "k" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def payload_size_bytes(rows: list) -> int:
    """Size of `rows` as the compact UTF-8 JSON a client would send — BYTES,
    not characters: `ensure_ascii=False` so a non-ASCII value counts its real
    encoded width (`"ř"` is 2 bytes, not the 6-character `\\u0159` escape),
    compact separators so the estimate is not padded by `json.dumps`'s default
    `", "`/`": "` whitespace. This is the one measure both the request cap
    (`validate_rows` -> `request_too_large`) and the per-app quota estimate
    (`tables_service.append_rows`) use, so a payload is never charged two
    different sizes."""
    return len(json.dumps(rows, ensure_ascii=False, separators=(",", ":"), default=str).encode("utf-8"))


def validate_rows(rows: list, declared: list[dict], *, max_rows: int, max_bytes: int) -> list[tuple]:
    """Validate a batch of append rows against a table's declared columns.

    Returns one tuple per row, values in DECLARED COLUMN ORDER with `None`
    for any key the row omitted — the exact shape `tables_store.append_part`
    binds as `INSERT ... VALUES (?, ...)` parameters, so no row content ever
    passes through string interpolation.
    """
    if not isinstance(rows, list) or not rows:
        raise SchemaError("no_rows", {})
    if len(rows) > max_rows:
        raise SchemaError("too_many_rows", {"max": max_rows, "count": len(rows)})

    size_bytes = payload_size_bytes(rows)
    if size_bytes > max_bytes:
        raise SchemaError("request_too_large", {"max_bytes": max_bytes, "size_bytes": size_bytes})

    names = [c["name"] for c in declared]
    name_set = set(names)
    out: list[tuple] = []
    for row_index, row in enumerate(rows):
        if not isinstance(row, dict):
            raise SchemaError("invalid_row", {"row_index": row_index})
        for key, value in row.items():
            if not isinstance(key, str) or key.startswith("_"):
                raise SchemaError("reserved_column", {"row_index": row_index, "column": key})
            if key not in name_set:
                raise SchemaError("unknown_column", {"row_index": row_index, "column": key})
            if value is not None and not isinstance(value, (bool, int, float, str)):
                raise SchemaError("non_scalar_value", {"row_index": row_index, "column": key})
        out.append(tuple(row.get(name) for name in names))
    return out


DECLARE_READ_BACK_S = 300.0
DECLARE_READ_BACK_EVERY_S = 5.0


def _declaration_landed(table_row: dict, declaration: dict) -> bool:
    try:
        requested, primary_key = validate_schema(
            declaration.get("columns") or [], declaration.get("primary_key"), max_columns=10_000
        )
    except SchemaError:
        return False
    stored = {c.get("name"): c.get("type") for c in table_row.get("columns") or [] if isinstance(c, dict)}
    if stored != {c["name"]: c["type"] for c in requested}:
        return False
    if declaration.get("primary_key") is not None and list(primary_key or []) != list(
        table_row.get("primary_key") or []
    ):
        return False
    description = declaration.get("description")
    return description is None or description == (table_row.get("description") or "")


def _read_back(table_row: dict | None, declaration: dict) -> dict | None:
    if table_row is None or not _declaration_landed(table_row, declaration):
        return None
    return {
        "view": table_row.get("view_name"),
        "table_registry_id": table_row.get("view_name"),
        "rebuild": table_row.get("rebuild", "pending"),
        "read_back": True,
    }


def _another_poll_fits(deadline: float) -> bool:
    return time.monotonic() + DECLARE_READ_BACK_EVERY_S <= deadline


def wait_for_declaration(fetch: Callable[[], dict | None], declaration: dict) -> dict | None:
    deadline = time.monotonic() + DECLARE_READ_BACK_S
    while (landed := _read_back(fetch(), declaration)) is None and _another_poll_fits(deadline):
        time.sleep(DECLARE_READ_BACK_EVERY_S)
    return landed


async def await_declaration(fetch: Callable[[], Awaitable[dict | None]], declaration: dict) -> dict | None:
    deadline = time.monotonic() + DECLARE_READ_BACK_S
    while (landed := _read_back(await fetch(), declaration)) is None and _another_poll_fits(deadline):
        await asyncio.sleep(DECLARE_READ_BACK_EVERY_S)
    return landed
