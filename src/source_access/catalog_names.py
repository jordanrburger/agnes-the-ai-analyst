from __future__ import annotations

import logging
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from src.source_access.refusals import SourceAccessRefusal

logger = logging.getLogger(__name__)

CATALOG_NAMES_HINT = (
    "While some BigQuery tables read as each person, Agnes runs statements under the service account only "
    "over tables named the way `agnes catalog` lists them: use the catalog name, not a BigQuery path "
    "(dataset.table, project.dataset.table or a backtick-quoted path). Write a correlated array path as "
    "UNNEST(alias.field)."
)

PIPE_SYNTAX_HINT = (
    "Pipe syntax is not supported for service-mode BigQuery queries on this instance while some BigQuery tables "
    "read as each person: write the statement without `|>`."
)

_TOKEN = re.compile(
    r"\s+|(?P<word>[A-Za-z_][A-Za-z0-9_]*)|(?P<number>[0-9][A-Za-z0-9_]*)|(?P<pipe>\|>)|(?P<quoted>`[^`]*`)|(?P<other>.)",
    re.DOTALL,
)
_PIPE = re.compile(r"\|\s*>")
_PLAIN_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_QUOTED_NAME = "a backtick-quoted name"

_RESETS = frozenset(
    {
        "SELECT",
        "WHERE",
        "GROUP",
        "HAVING",
        "QUALIFY",
        "WINDOW",
        "ORDER",
        "LIMIT",
        "UNION",
        "INTERSECT",
        "EXCEPT",
    }
)
_TABLE_ARGUMENTS = frozenset({"TABLE", "MODEL"})
_CLAUSE_WORDS = _RESETS | {"FROM", "JOIN", "WITH"}
_KEYWORDS = _CLAUSE_WORDS | _TABLE_ARGUMENTS
_QUERY_OPENERS = frozenset({"SELECT", "WITH", "FROM"})
_COMPARISON_NEGATORS = frozenset({"IS", "NOT"})
_AFTER_TABLE = frozenset(
    {
        "WHERE",
        "JOIN",
        "LEFT",
        "RIGHT",
        "INNER",
        "FULL",
        "CROSS",
        "NATURAL",
        "ON",
        "USING",
        "GROUP",
        "ORDER",
        "LIMIT",
        "HAVING",
        "QUALIFY",
        "WINDOW",
        "UNION",
        "INTERSECT",
        "EXCEPT",
        "TABLESAMPLE",
        "FOR",
    }
)
_OPERATOR_AFTER_TABLE = re.compile(
    r"\s*(?:(?:PIVOT|MATCH_RECOGNIZE)\s*\(|UNPIVOT\s*(?:\(|(?:INCLUDE|EXCLUDE)\b))", re.IGNORECASE
)
_STATEMENT_START = re.compile(r"[\s(]*(?:SELECT|WITH)\b", re.IGNORECASE)
ADDABLE_LEAD_BUDGET = 420
_NEXT_TOKEN = re.compile(r"\s*(?:(?P<word>[A-Za-z_][A-Za-z0-9_]*)|(?P<other>.))?", re.DOTALL)


@dataclass
class _Frame:
    call: bool = False
    first: str = ""
    tokens: int = 0
    has_select: bool = False
    in_from: bool = False
    expect_table: bool = False
    leading: bool = False

    def reads_tables_after_from(self) -> bool:
        return not self.call or self.has_select or self.first in _QUERY_OPENERS


@dataclass
class _Scan:
    frames: list[_Frame] = field(default_factory=lambda: [_Frame()])
    previous: str = ""
    before_previous: str = ""
    after_name: bool = False

    def step(self, previous: str, *, name: bool) -> None:
        self.before_previous = self.previous
        self.previous = previous
        self.after_name = name


def _tokens(masked: str) -> list[tuple[str, str]]:
    return [(kind, text) for kind, text, _start in _tokens_with_starts(masked)]


def _tokens_with_starts(masked: str) -> list[tuple[str, str, int]]:
    found: list[tuple[str, str, int]] = []
    for match in _TOKEN.finditer(masked):
        kind = match.lastgroup
        if kind is not None:
            found.append((kind, match.group(kind), match.start()))
    return found


def _item(tokens: list[tuple[str, str]], start: int, *, table: bool) -> tuple[list[str], int]:
    joiners = {".", "-"} if table else {"."}
    parts: list[str] = []
    current = ""
    i = start
    expecting_part = True
    while i < len(tokens):
        kind, text = tokens[i]
        if kind in ("word", "number") and expecting_part:
            current += text
            expecting_part = False
            i += 1
        elif kind == "quoted" and expecting_part and table:
            pieces = text[1:-1].split(".")
            current += pieces[0]
            for piece in pieces[1:]:
                parts.append(current)
                current = piece
            expecting_part = False
            i += 1
        elif kind == "other" and text == "*" and table and not expecting_part and current.upper() not in _KEYWORDS:
            current += text
            i += 1
        elif kind == "other" and text in joiners:
            follows = tokens[i + 1][0] if i + 1 < len(tokens) else ""
            if not table and (follows not in ("word", "number") or current.upper() in _KEYWORDS):
                break
            if text == ".":
                parts.append(current)
                current = ""
            else:
                current += text
            expecting_part = True
            i += 1
        else:
            break
    parts.append(current)
    return parts, i


def _violation(parts: list[str], names: frozenset[str]) -> str | None:
    if any(p[:1].isdigit() for p in parts if p):
        return "a numeric BigQuery project"
    if len(parts) >= 2 and ".".join(parts).lower() not in names:
        return "a BigQuery path"
    return None


def _scan(masked: str, visit: Callable[[list[str], int, int], str | None]) -> str | None:
    state = _Scan()
    tokenized = _tokens_with_starts(masked)
    tokens = [(kind, text) for kind, text, _start in tokenized]
    starts = [start for _kind, _text, start in tokenized]
    i = 0
    while i < len(tokens):
        frame = state.frames[-1]
        kind, text = tokens[i]
        if kind in ("word", "number", "quoted") or (kind == "other" and text == "." and frame.expect_table):
            parts, end = _item(tokens, i, table=frame.expect_table)
            if end == i:
                end = i + 1
            single = parts[-1].upper() if len(parts) == 1 and kind != "quoted" else ""
            if not frame.tokens and kind == "word":
                frame.first = single
            table = frame.expect_table and not (len(parts) == 1 and single in _CLAUSE_WORDS)
            calls = end < len(tokens) and tokens[end] == ("other", "(")
            if table and not calls:
                found = visit(parts, starts[i], starts[end - 1] + len(tokens[end - 1][1]))
                if found:
                    return found
            if table:
                frame.expect_table = False
            elif len(parts) == 1 and kind == "word":
                _keyword(state, frame, single)
            frame.tokens += 1
            state.step(single, name=kind != "number")
            i = end
            continue
        if kind == "pipe":
            frame.in_from = False
            frame.expect_table = False
        elif text == "(":
            inherited = frame.expect_table
            leading = not frame.tokens
            frame.expect_table = False
            frame.tokens += 1
            state.frames.append(
                _Frame(call=state.after_name and not inherited, expect_table=inherited, leading=leading)
            )
            state.step("(", name=False)
            i += 1
            continue
        elif text == ")":
            if len(state.frames) == 1:
                return "an unbalanced parenthesis"
            closed = state.frames.pop()
            if closed.leading and not closed.call and (closed.has_select or closed.first in _QUERY_OPENERS):
                state.frames[-1].has_select = True
        elif text == ",":
            frame.expect_table = frame.in_from
        elif text == ";":
            state.frames[:] = [_Frame()]
        frame.tokens += 1
        state.step(text, name=False)
        i += 1
    return None


def _keyword(state: _Scan, frame: _Frame, word: str) -> None:
    if word == "SELECT":
        frame.has_select = True
    if word in _RESETS:
        frame.in_from = False
        frame.expect_table = False
    elif word == "FROM":
        compares = state.previous == "DISTINCT" and state.before_previous in _COMPARISON_NEGATORS
        if not compares and frame.reads_tables_after_from():
            frame.in_from = True
            frame.expect_table = True
    elif word == "JOIN":
        frame.in_from = True
        frame.expect_table = True
    elif word in _TABLE_ARGUMENTS:
        frame.expect_table = True
    elif word in ("ON", "USING"):
        frame.expect_table = False


def table_position_names(sql: str) -> list[list[str]]:
    return [parts for _start, _end, parts in table_position_entries(sql)]


def table_position_entries(sql: str) -> list[tuple[int, int, list[str]]]:
    from src.sql_masking import mask_engine_sql

    masked = mask_engine_sql(sql or "", dialect="bigquery", mask_identifiers=False)
    found: list[tuple[int, int, list[str]]] = []

    def _collect(parts: list[str], start: int, end: int) -> None:
        found.append((start, end, [p.strip() for p in parts]))

    if _scan(masked, _collect) is not None:
        raise ValueError("unbalanced parenthesis")
    return found


def uses_pipe_syntax(sql: str) -> bool:
    from src.sql_masking import mask_engine_sql

    return bool(_PIPE.search(mask_engine_sql(sql or "", dialect="bigquery")))


def refuse_pipe_syntax(user: Any, sql: str) -> None:
    from app.auth.session_binding import acting_user_id
    from src.source_access.bq_references import UNPARSED_HINT
    from src.sql_masking import UnterminatedSqlLiteralError

    try:
        piped = uses_pipe_syntax(sql)
    except UnterminatedSqlLiteralError:
        raise SourceAccessRefusal(
            "passthrough_path_unsupported", hint=UNPARSED_HINT, user_id=acting_user_id(user), variant="unparsed"
        ) from None
    if piped:
        raise SourceAccessRefusal(
            "passthrough_path_unsupported",
            hint=PIPE_SYNTAX_HINT,
            user_id=acting_user_id(user),
            found="pipe syntax",
            variant="pipe_syntax",
        )


def _quoted_name_violation(masked: str) -> bool:
    tokens = _tokens(masked)
    for i, (kind, text) in enumerate(tokens):
        if kind == "quoted":
            if _PLAIN_IDENTIFIER.fullmatch(text[1:-1]) is None:
                return True
            if i + 1 < len(tokens) and tokens[i + 1] == ("other", "."):
                return True
        elif kind == "other" and text == "`":
            return True
    return False


def physical_reference(sql: str, *, catalog_names: Iterable[str] = ()) -> str | None:
    from src.sql_masking import UnterminatedSqlLiteralError, mask_engine_sql

    try:
        masked = mask_engine_sql(sql or "", dialect="bigquery", mask_identifiers=False)
    except UnterminatedSqlLiteralError:
        return "an unterminated literal, quoted name or comment"
    if "`" in masked and _quoted_name_violation(masked):
        return _QUOTED_NAME
    names = frozenset(n.lower() for n in catalog_names if n)
    return _scan(masked, lambda parts, _start, _end: _violation(parts, names))


def _catalog_names() -> list[str]:
    from src.repositories import table_registry_repo

    return [str(r.get("name") or "") for r in table_registry_repo().list_all()]


def assert_catalog_names_only(user: Any, sql: str, *, admin: bool) -> None:
    from src.source_access.bq_references import gate_active

    if not gate_active():
        return
    refuse_pipe_syntax(user, sql)
    if admin:
        return
    found = physical_reference(sql, catalog_names=_catalog_names())
    if found is None:
        return
    from app.auth.session_binding import acting_user_id

    names = readable_catalog_names(user, sql)
    addable = addable_catalog_names(user, sql)
    use = "Use: " + "; ".join(f"{written} -> {name}" for written, name in names.items()) + ". " if names else ""
    hint = use + _addable_lead(addable, ADDABLE_LEAD_BUDGET - len(use)) + CATALOG_NAMES_HINT
    refusal = SourceAccessRefusal(
        "passthrough_path_unsupported",
        hint=hint,
        user_id=acting_user_id(user),
        found=found,
        variant="catalog_names",
        **({"catalog_names": names} if names else {}),
    )
    if addable:
        refusal.extra["addable_packages"] = addable
    raise refusal


def _addable_lead(addable: dict[str, dict[str, Any]], budget: int) -> str:
    lines: list[str] = []
    used = 0
    for entry in addable.values():
        line = (
            f"'{entry['catalog_name']}' is not in your stack; add its Data Package with "
            f"`agnes stack add data_package {entry['packages'][0]['id']}`, then query it by that name. "
        )
        if used + len(line) > budget:
            break
        lines.append(line)
        used += len(line)
    left = len(addable) - len(lines)
    if left:
        lines.append(f"{left} more in addable_packages. ")
    return "".join(lines)


def addable_catalog_names(user: Any, sql: str, *, limit: int = 3) -> dict[str, dict[str, Any]]:
    from src.rbac import addable_packages_of_table, can_access_table

    found: dict[str, dict[str, Any]] = {}
    try:
        entries = table_position_entries(sql)
        job_project = _job_project()
        located = _registered_locations()
        for _start, _end, parts in entries:
            written = ".".join(parts)
            location = _location(parts, job_project)
            if location is None or written in found or len(found) >= limit:
                continue
            rows = located.get(location, [])
            if any(can_access_table(user, str(row.get("id") or "")) for row in rows):
                continue
            for row in rows:
                table_id = str(row.get("id") or "")
                packages = addable_packages_of_table(user, table_id) if table_id else []
                if packages:
                    found[written] = {
                        "catalog_name": str(row.get("name") or table_id),
                        "packages": [{"id": str(p["id"]), "name": str(p["name"])} for p in packages],
                    }
                    break
    except Exception as exc:  # noqa: BLE001
        logger.info("addable package lookup skipped: %s", type(exc).__name__)
    return found


def _job_project() -> str | None:
    from connectors.bigquery.access import bigquery_projects

    projects = bigquery_projects()
    return str((projects.billing or projects.data) if projects else "").lower() or None


def _registered_locations() -> dict[tuple[str, str, str], list[Any]]:
    from connectors.bigquery.access import bq_row_target
    from src.source_access.modes import current_snapshot

    snapshot = current_snapshot()
    located: dict[tuple[str, str, str], list[Any]] = {}
    for row in snapshot.rows:
        if (row.get("query_mode") or "") == "materialized":
            continue
        dataset, table, project = bq_row_target(dict(row))
        resolved = str(project or snapshot.default_project or "").lower() or None
        if dataset and table and resolved:
            located.setdefault((resolved, str(dataset), str(table)), []).append(row)
    return located


def _location(parts: list[str], job_project: str | None) -> tuple[str, str, str] | None:
    if not 2 <= len(parts) <= 3:
        return None
    project = parts[0].lower() if len(parts) == 3 else job_project
    if project is None or "*" in parts[-1]:
        return None
    return project, parts[-2], parts[-1]


def readable_catalog_names(user: Any, sql: str, *, limit: int = 10) -> dict[str, str]:
    from src.rbac import can_access_table

    try:
        entries = table_position_entries(sql)
        job_project = _job_project()
    except Exception:  # noqa: BLE001
        return {}
    located = _registered_locations()
    names: dict[str, str] = {}
    for _start, _end, parts in entries:
        written = ".".join(parts)
        location = _location(parts, job_project)
        if location is None or written in names or len(names) >= limit:
            continue
        for row in located.get(location, []):
            table_id = str(row.get("id") or "")
            if table_id and can_access_table(user, table_id):
                names[written] = str(row.get("name") or table_id)
                break
    return names


_BIGQUERY_RESERVED = frozenset(
    (
        "ALL AND ANY ARRAY AS ASC ASSERT_ROWS_MODIFIED AT BETWEEN BY CASE CAST "
        "COLLATE CONTAINS CREATE CROSS CUBE CURRENT DEFAULT DEFINE DESC DISTINCT ELSE END "
        "ENUM ESCAPE EXCEPT EXCLUDE EXISTS EXTRACT FALSE FETCH FOLLOWING FOR FROM FULL "
        "GRAPH_TABLE GROUP GROUPING GROUPS HASH HAVING IF IGNORE IN INNER INTERSECT INTERVAL "
        "INTO IS JOIN LATERAL LEFT LIKE LIMIT LOOKUP MERGE NATURAL NEW NO "
        "NOT NULL NULLS OF ON OR ORDER OUTER OVER PARTITION PRECEDING PROTO "
        "QUALIFY RANGE RECURSIVE RESPECT RIGHT ROLLUP ROWS SELECT SET SOME STRUCT TABLESAMPLE "
        "THEN TO TREAT TRUE UNBOUNDED UNION UNNEST USING WHEN WHERE WINDOW WITH "
        "WITHIN "
    ).split()
)


def _implicit_alias(masked: str, end: int, name: str, table: str) -> str | None:
    if name.lower() == table.lower() or _PLAIN_IDENTIFIER.fullmatch(table) is None:
        return ""
    from src.sql_gate.parse import reserved_keywords

    if table.upper() in _BIGQUERY_RESERVED:
        return ""
    if _OPERATOR_AFTER_TABLE.match(masked, end):
        return f" AS {table}"
    following = _NEXT_TOKEN.match(masked, end)
    word = following.group("word") if following else None
    other = following.group("other") if following else None
    explicit = not (
        (word is None and other is None) or other in (")", ",", ";") or (word or "").upper() in _AFTER_TABLE
    )
    if explicit:
        return ""
    return None if table.lower() in reserved_keywords() else f" AS {table}"


@dataclass
class _Surroundings:
    every: frozenset[str]
    bare: frozenset[str]
    before: list[str]


def _surroundings(masked: str, spans: list[tuple[int, int]]) -> _Surroundings:
    tokens = _tokens_with_starts(masked)
    every: set[str] = set()
    bare: set[str] = set()
    before = [""] * len(spans)
    span = 0
    previous = ""
    for i, (kind, text, start) in enumerate(tokens):
        while span < len(spans) and spans[span][1] <= start:
            span += 1
        if span < len(spans) and spans[span][0] <= start:
            if spans[span][0] == start:
                before[span] = previous
            previous = ""
            continue
        previous = text.upper() if kind == "word" else ""
        if kind not in ("word", "quoted"):
            continue
        name = text.strip("`").lower()
        every.add(name)
        if i + 1 == len(tokens) or tokens[i + 1][:2] != ("other", "."):
            bare.add(name)
    return _Surroundings(frozenset(every), frozenset(bare), before)


def _rewritten_paths(user: Any, sql: str, is_admin: Callable[[], bool]) -> tuple[str, dict[str, str]]:
    from src.rbac import can_access_table
    from src.source_access.bq_references import gate_active
    from src.sql_masking import mask_engine_sql

    paths = sorted(entry for entry in table_position_entries(sql) if len(entry[2]) >= 2)
    if not paths or any(len(parts) != 3 for _start, _end, parts in paths):
        return sql, {}
    if not gate_active() or is_admin():
        return sql, {}
    masked = mask_engine_sql(sql, dialect="bigquery", mask_identifiers=False)
    if _STATEMENT_START.match(masked) is None:
        return sql, {}
    around = _surroundings(masked, [(start, end) for start, end, _parts in paths])
    in_scope = around.every | {parts[-1].lower() for _start, _end, parts in paths}
    located = _registered_locations()
    names: dict[str, str] = {}
    pieces: list[str] = []
    catalog: frozenset[str] | None = None
    cursor = 0
    for index, (start, end, parts) in enumerate(paths):
        written = ".".join(parts)
        if masked[start:end].replace("`", "") != written or around.before[index] in _TABLE_ARGUMENTS:
            return sql, {}
        location = _location(parts, None)
        rows = located.get(location, []) if location else []
        if len(rows) != 1 or parts[0].lower() in in_scope:
            return sql, {}
        table_id, name = str(rows[0].get("id") or ""), str(rows[0].get("name") or "")
        if not table_id or _PLAIN_IDENTIFIER.fullmatch(name) is None or name.lower() in around.bare:
            return sql, {}
        if not can_access_table(user, table_id):
            return sql, {}
        alias = _implicit_alias(masked, end, name, parts[-1])
        if alias is None:
            return sql, {}
        if alias and catalog is None:
            catalog = frozenset(known.lower() for known in _catalog_names())
        if alias and parts[-1].lower() in (catalog or ()):
            return sql, {}
        names[written] = name
        pieces += [sql[cursor:start], name, alias]
        cursor = end
    pieces.append(sql[cursor:])
    rewritten = "".join(pieces)
    if physical_reference(rewritten) is not None:
        return sql, {}
    return rewritten, names


def rewrite_registered_paths(user: Any, sql: str, *, is_admin: Callable[[], bool]) -> tuple[str, dict[str, str]]:
    try:
        return _rewritten_paths(user, sql or "", is_admin) if sql else (sql, {})
    except Exception as exc:  # noqa: BLE001
        logger.info("BigQuery path rewrite skipped: %s", type(exc).__name__)
        return sql, {}
