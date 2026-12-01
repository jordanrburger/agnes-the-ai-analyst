"""Map a raw DuckDB binder/catalog error string onto the concrete next
step that resolves it, without touching the original text.

Production finding (2026-09-09): `query` is the most-used and most
error-prone tool on a live instance -- nearly all of a day's 27 failures
were an agent guessing a column name. DuckDB's own message is either
misleading (names an ALIAS, e.g. `Values list "s" does not have a
column named "X"`, never the underlying table) or silent about which
relation to check at all (`Referenced column "X" not found in FROM
clause!`). Neither tells the caller to run `schema <table>` first.

Deliberately stdlib-only (`re`). This module is reachable from the
server (`app/api/query.py`) AND from `cli/query_hints.py`, which ships
in the CLI-only wheel an analyst `uv tool install`s -- that install never
pulls in the `[server]` extra that carries heavier SQL-parsing libraries
(sqlglot), so the alias/table extraction below is a best-effort regex
scan, not a real parse. That's acceptable here: a wrong or missed alias
resolution degrades to a slightly less specific hint, never to a wrong
answer, because the original DuckDB error is always still there too.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping

ColumnsOf = Callable[[str], list[str] | None]

_LISTED_COLUMNS_LIMIT = 1500


def query_truncation_hint(result: Mapping[str, object], *, limit_option: str = "limit") -> str | None:
    cap = result.get("truncated_limit")
    if not result.get("truncated") or type(cap) is not int:
        return None
    row_unit = "row" if cap == 1 else "rows"
    match result.get("truncated_reason"):
        case "limit":
            return f"Request {limit_option} ({cap:,} {row_unit}) reached. Increase {limit_option} to request more rows."
        case "row_ceiling":
            return (
                f"Server row ceiling query.max_rows ({cap:,} {row_unit}) reached. "
                f"Filter the rows or ask an admin to raise it. Increase {limit_option} as needed after the ceiling changes."
            )
        case "size_cap":
            byte_unit = "byte" if cap == 1 else "bytes"
            return (
                f"Server answer size cap query.max_result_bytes ({cap:,} {byte_unit}) reached. "
                "Select fewer columns, filter the rows, or ask an admin to raise it."
            )
    return None


# ---------------------------------------------------------------------------
# column not found on a relation
# ---------------------------------------------------------------------------

# `Table "alias" does not have a column named "col"` -- the common shape.
# DuckDB also phrases the same class of error `Values list "alias" does
# not have a column named "col"` for some query shapes (seen in production
# against a JOIN whose right side went through a subquery); both name the
# relation as a bare quoted noun immediately before the fixed phrase.
_RELATION_COLUMN_MISS_RE = re.compile(r'(?:Values list|Table) "([^"]+)" does not have a column named "([^"]+)"')

# DuckDB gives no relation at all for this shape -- every table referenced
# by the statement is a candidate.
_REFERENCED_COLUMN_RE = re.compile(r'Referenced column "([^"]+)" not found in FROM clause')

# One FROM/JOIN clause: a table name (bare, dotted, or double-quoted) plus
# an optional alias. Best-effort only -- see module docstring.
_SEGMENT = r'(?:"[^"]+"|[A-Za-z_][\w$-]*)'
_FROM_JOIN_RE = re.compile(
    r"\b(?:FROM|JOIN)\s+(?P<table>" + _SEGMENT + r"(?:\s*\.\s*" + _SEGMENT + r")*)"
    r'(?:\s+(?:AS\s+)?(?P<alias>"[^"]+"|[A-Za-z_]\w*))?',
    re.IGNORECASE,
)

# Words that can legally follow a table name in a FROM/JOIN clause without
# being an alias -- otherwise `FROM a JOIN b` would read "JOIN" as `a`'s alias.
_NOT_AN_ALIAS = frozenset(
    {
        "on",
        "using",
        "join",
        "left",
        "right",
        "inner",
        "outer",
        "cross",
        "full",
        "natural",
        "where",
        "group",
        "order",
        "limit",
        "having",
        "union",
        "select",
        "qualify",
        "window",
    }
)


def _relation_name(raw: str) -> str:
    """The relation a qualified reference points at, as `schema` takes it.

    SQL lets every segment of a qualified name carry its own quotes, so
    ``"main"."orders" o`` is one reference, not a table called ``main``.
    Only the last segment is a name Agnes's `schema` understands — a
    catalogue/schema prefix is never a valid argument to it — so that is
    what the hint reports, whether the qualification was written bare
    (``main.orders``) or quoted per segment.
    """
    segments = [seg.strip().strip('"') for seg in raw.split(".")]
    segments = [seg for seg in segments if seg]
    return segments[-1] if segments else raw.strip().strip('"')


def _table_aliases(sql: str) -> dict[str, str]:
    """Best-effort ``{lowercased alias-or-table-name: original-case table
    name}`` map built from every FROM/JOIN clause in ``sql``."""
    aliases: dict[str, str] = {}
    for m in _FROM_JOIN_RE.finditer(sql or ""):
        raw = m.group("table")
        table = _relation_name(raw)
        # Both spellings resolve: the error may name the qualified form or
        # the bare relation, and either has to reach the same hint.
        aliases.setdefault(raw.strip().strip('"').lower(), table)
        aliases.setdefault(table.lower(), table)
        alias = m.group("alias")
        if alias:
            alias_bare = alias.strip('"')
            if alias_bare.lower() not in _NOT_AN_ALIAS:
                aliases[alias_bare.lower()] = table
    return aliases


def _referenced_tables(sql: str) -> list[str]:
    """Distinct table names referenced by ``sql``'s FROM/JOIN clauses, in
    first-seen order."""
    seen: list[str] = []
    for m in _FROM_JOIN_RE.finditer(sql or ""):
        table = _relation_name(m.group("table"))
        if table not in seen:
            seen.append(table)
    return seen


def _real_columns(table: str, columns_of: ColumnsOf | None) -> str | None:
    if columns_of is None:
        return None
    try:
        names = columns_of(table)
    except Exception:
        return None
    if not names:
        return None
    listed: list[str] = []
    used = 0
    for name in names:
        if used + len(name) + 2 > _LISTED_COLUMNS_LIMIT:
            break
        listed.append(name)
        used += len(name) + 2
    rest = len(names) - len(listed)
    more = f" and {rest} more (run `schema {table}` for all of them)" if rest else ""
    return f"Its columns: {', '.join(listed)}{more}."


def _single_table_hint(subject: str, table: str, column: str, columns_of: ColumnsOf | None) -> str:
    real = _real_columns(table, columns_of)
    if real:
        return f"Hint: {subject} has no column named {column!r}. {real}"
    return (
        f"Hint: {subject} has no column named {column!r}. Run "
        f"`schema {table}` (CLI) or the `schema` MCP tool to see its "
        "real columns before retrying."
    )


def _unresolved_column_hint(column: str, tables: list[str], columns_of: ColumnsOf | None = None) -> str:
    if len(tables) == 1:
        real = _real_columns(tables[0], columns_of)
        if real:
            return f"Hint: `{tables[0]}` may not have a column named {column!r}. {real}"
        return (
            f"Hint: `{tables[0]}` may not have a column named {column!r}. Run "
            f"`schema {tables[0]}` (CLI) or the `schema` MCP tool to see its "
            "real columns before retrying."
        )
    if tables:
        listed = ", ".join(f"`{t}`" for t in tables)
        return (
            f"Hint: no table in this query has a column named {column!r}. Run "
            f"`schema` on each of {listed} (or the `schema` MCP tool) before "
            "retrying."
        )
    return (
        f"Hint: no table in this query has a column named {column!r}. Run "
        "`schema <table>` (or the `schema` MCP tool) to see its real "
        "columns before retrying."
    )


def column_not_found_hint(error_text: str, sql: str, columns_of: ColumnsOf | None = None) -> str | None:
    """Return a hint pointing at ``schema <table>`` for the relation a
    DuckDB "column not found" error refers to, or ``None`` if
    ``error_text`` doesn't match either known shape.

    Handles two DuckDB message shapes:

    - ``Table``/``Values list`` ``"alias" does not have a column named
      "col"`` -- the alias is resolved to its underlying table by
      scanning ``sql``'s FROM/JOIN clauses, so the hint names the real
      table Agnes's `schema` command understands, not the bare alias
      DuckDB gave.
    - ``Referenced column "col" not found in FROM clause!`` -- DuckDB
      names no relation at all; every table `sql` references becomes a
      candidate (named directly when there's only one).
    """
    m = _RELATION_COLUMN_MISS_RE.search(error_text)
    if m:
        alias, column = m.group(1), m.group(2)
        table = _table_aliases(sql).get(alias.lower())
        if table:
            subject = f"`{table}`" if table.lower() == alias.lower() else f"`{table}` (aliased `{alias}`)"
            return _single_table_hint(subject, table, column, columns_of)
        # Alias didn't resolve (best-effort scan missed it) -- fall back to
        # listing every table rather than suggesting `schema <alias>`,
        # which would itself fail (the alias is not a real table id).
        return _unresolved_column_hint(column, _referenced_tables(sql), columns_of)
    m = _REFERENCED_COLUMN_RE.search(error_text)
    if m:
        return _unresolved_column_hint(m.group(1), _referenced_tables(sql), columns_of)
    return None


# ---------------------------------------------------------------------------
# table not found at all
# ---------------------------------------------------------------------------

# `unregistered_table_hint` runs on `str(e)` of ANY failing query
# (`app/api/query.py`'s `except Exception` handler), and DuckDB echoes the
# caller's own quoted identifier back into the message verbatim -- an
# attacker controls this text.
#
# ReDoS note (security playbook section 5): the pattern used to be
# `Table with name (.+?) does not exist` -- no DOTALL, so `.` already excludes
# "\n", but every occurrence of the fixed prefix that is not followed by the
# fixed suffix makes `.search()` rescan all the way to the next newline (or
# end of string) before giving up on that occurrence, so a long run of the
# prefix with no closer is quadratic. `_find_table_not_exist` below finds the
# same leftmost match without backtracking: split on "\n" only (not
# `str.splitlines()`, which treats more characters as line breaks than a
# non-DOTALL `.` does), then per line the first occurrence of the prefix and
# the first occurrence of the suffix at least one character after it -- if
# that fails, no LATER prefix occurrence on the same line can succeed either
# (its search window for the suffix is a subset of the first one's), so the
# whole line is skipped in one step.
_TABLE_NOT_EXIST_PREFIX = "Table with name "
_TABLE_NOT_EXIST_SUFFIX = " does not exist"

# Keboola storage paths look like `in.c-<bucket>.<table>` / `out.c-<bucket>.
# <table>` -- the shape an agent copies straight from the semantic layer's
# source-system binding instead of the table's registered id.
_KEBOOLA_BUCKET_PATH_RE = re.compile(r"^(?:in|out)\.c[-_]", re.IGNORECASE)


def _table_not_exist_name(error_text: str) -> str | None:
    """The name captured by ``Table with name <name> does not exist``, or
    ``None`` -- equivalent to the old ``_TABLE_NOT_EXIST_RE.search(error_text)``
    with ``.group(1)``, but linear."""
    for line in error_text.split("\n"):
        start = line.find(_TABLE_NOT_EXIST_PREFIX)
        if start == -1:
            continue
        body_start = start + len(_TABLE_NOT_EXIST_PREFIX)
        # `(.+?)` needs at least one character, so the suffix must start no
        # earlier than one character after the prefix ends.
        end = line.find(_TABLE_NOT_EXIST_SUFFIX, body_start + 1)
        if end != -1:
            return line[body_start:end]
    return None


def missing_table_name(error_text: str) -> str | None:
    return _table_not_exist_name(error_text)


def _looks_like_source_system_path(name: str) -> bool:
    """True when ``name`` looks like a source-system path (a Keboola
    bucket.table id, a BigQuery dataset.table, ...) rather than a
    registered Agnes catalog id -- a dotted name matching the Keboola
    bucket-path shape, or one with two or more dots (registered ids are
    plain slugs)."""
    return "." in name and (_KEBOOLA_BUCKET_PATH_RE.match(name) is not None or name.count(".") >= 2)


def unregistered_table_hint(error_text: str) -> str | None:
    """Return a hint pointing at ``catalog`` for a DuckDB "table does not
    exist" Catalog Error, or ``None`` if ``error_text`` doesn't match.

    When the unresolvable name looks like a source-system path rather
    than a registered id (dots, a bucket-style prefix), the hint says so
    explicitly -- DuckDB's own "Did you mean" suggestion in this case is
    an unrelated table name and doesn't help.
    """
    name = _table_not_exist_name(error_text)
    if name is None:
        return None
    return unregistered_table_name_hint(name)


_CATALOG_SUGGESTION_MARKERS = ('Did you mean "', "Did you mean: ")
_FUNCTION_ERROR_PREFIXES = tuple(
    f"Catalog Error: {kind} with name "
    for kind in ("Scalar Function", "Table Function", "Aggregate Function", "Pragma Function", "Macro Function")
)


def without_catalog_suggestion(error_text: str) -> str:
    if error_text.startswith(_FUNCTION_ERROR_PREFIXES):
        return error_text
    kept = []
    for line in error_text.split("\n"):
        cuts = [at for at in (line.find(marker) for marker in _CATALOG_SUGGESTION_MARKERS) if at != -1]
        if not cuts:
            kept.append(line)
        elif line[: min(cuts)].strip():
            kept.append(line[: min(cuts)].rstrip())
    return "\n".join(kept)


def source_system_path_hint(name: str) -> str | None:
    name = name.strip()
    if not _looks_like_source_system_path(name):
        return None
    return (
        f"Hint: `{name}` looks like a source-system path (e.g. a Keboola "
        "bucket.table id or a BigQuery dataset.table), not a registered "
        "Agnes table id. Run `catalog` to find the table's registered "
        "id, then query that instead."
    )


def unregistered_table_name_hint(name: str) -> str:
    name = name.strip()
    source_path = source_system_path_hint(name)
    if source_path is not None:
        return source_path
    return (
        f"Hint: `{name}` is not a registered table. Run `catalog` to see "
        "what's available (or `catalog --json` for machine-readable output)."
    )
