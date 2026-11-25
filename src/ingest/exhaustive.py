from __future__ import annotations

import csv
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from decimal import Decimal, localcontext
from typing import Literal

MAX_DOCUMENTS = 256
MAX_DOCUMENT_CHARS = 1_000_000
MAX_SNAPSHOT_CHARS = 4_000_000
MAX_ROWS = 25_000
MAX_RESULT_ITEMS = 1_000
MAX_CITATION_CHARS = 2_048
MAX_RESPONSE_CHARS = 500_000

_NAME = re.compile(r"[a-z][a-z0-9_]{0,63}")
_FENCE = re.compile(r"```agnes-evidence-v1 ([a-z][a-z0-9_]{0,63})")
_HEADING = re.compile(r"#{1,6} ([a-z][a-z0-9_]{0,63})")
_SEPARATOR = re.compile(r":?-{3,}:?")
_AMOUNT = re.compile(r"-?(?:0|[1-9][0-9]{0,23})(?:\.[0-9]{1,12})?")
_VERSION = re.compile(r"0|[1-9][0-9]{0,17}")


@dataclass(frozen=True)
class EvidenceDocument:
    file_id: str
    revision: str
    text: str
    indexed: bool = True
    source_url: str | None = None


@dataclass(frozen=True)
class EvidenceSnapshot:
    token: str
    documents: tuple[EvidenceDocument, ...]
    complete: bool


@dataclass(frozen=True)
class ExhaustiveQuery:
    operation: Literal["list", "sum", "join"]
    table: str
    key: str
    field: str
    unit: str | None = None
    join_table: str | None = None
    join_key: str | None = None
    join_field: str | None = None
    version_field: str | None = None


@dataclass(frozen=True)
class EvidenceCitation:
    file_id: str
    revision: str
    line: int
    quote: str
    source_url: str | None = None


@dataclass(frozen=True)
class EvidenceItem:
    values: tuple[str, ...]
    citations: tuple[EvidenceCitation, ...]


@dataclass(frozen=True)
class ExhaustiveResult:
    status: Literal["complete", "incomplete"]
    reason: str | None = None
    items: tuple[EvidenceItem, ...] = ()
    total: str | None = None
    unit: str | None = None


class _Incomplete(Exception):
    pass


@dataclass(frozen=True)
class _Row:
    values: dict[str, str]
    citation: EvidenceCitation


def _validate(query: ExhaustiveQuery) -> None:
    if query.operation not in ("list", "sum", "join"):
        raise ValueError("unsupported exhaustive query operation")
    join_parts = (query.join_table, query.join_key, query.join_field)
    if query.operation == "join" and not all(join_parts):
        raise ValueError("join requires join_table, join_key and join_field")
    if query.operation != "join" and any(part is not None for part in join_parts):
        raise ValueError("unexpected join parameters")
    for name in (query.table, query.key, query.field, *join_parts, query.version_field):
        if name is not None and not _NAME.fullmatch(name):
            raise ValueError("invalid evidence table or column name")
    if query.operation == "sum":
        if not query.unit or len(query.unit) > 32 or query.unit != query.unit.strip():
            raise ValueError("sum requires an explicit unit")
    elif query.unit is not None:
        raise ValueError("unexpected unit")


def _cells(line: str) -> list[str]:
    if len(line) > MAX_CITATION_CHARS:
        raise _Incomplete("budget_exceeded")
    try:
        return next(csv.reader([line], strict=True))
    except csv.Error as exc:
        raise _Incomplete("invalid_evidence_table") from exc


def _pipe_cells(line: str) -> list[str]:
    if len(line) > MAX_CITATION_CHARS:
        raise _Incomplete("budget_exceeded")
    if not (line.startswith("|") and line.endswith("|")) or any(c in line for c in "<>`[]"):
        raise _Incomplete("invalid_evidence_table")
    cells = []
    value = []
    escaped = False
    for c in line[1:]:
        if escaped:
            if c not in "|\\_*-":
                raise _Incomplete("invalid_evidence_table")
            value.append(c)
            escaped = False
        elif c == "\\":
            escaped = True
        elif c == "|":
            cells.append("".join(value).strip())
            value = []
        else:
            value.append(c)
    if escaped or value:
        raise _Incomplete("invalid_evidence_table")
    return cells


def _tables(doc: EvidenceDocument) -> Iterator[tuple[str, list[str], _Row | None]]:
    lines = doc.text.replace("\r\n", "\n").split("\n")
    pos = 0
    found = False
    while pos < len(lines):
        line = lines[pos]
        pos += 1
        if not line.strip():
            continue
        fence = _FENCE.fullmatch(line)
        marker = fence or _HEADING.fullmatch(line.replace("\\_", "_"))
        if marker is None:
            raise _Incomplete("unsupported_document")
        found = True
        table = marker[1]
        while not fence and pos < len(lines) and not lines[pos].strip():
            pos += 1
        split = _cells if fence else _pipe_cells
        if pos == len(lines):
            raise _Incomplete("invalid_evidence_table")
        header = split(lines[pos])
        pos += 1
        if not header or len(set(header)) != len(header) or not all(_NAME.fullmatch(col) for col in header):
            raise _Incomplete("invalid_evidence_table")
        if not fence:
            separators = split(lines[pos]) if pos < len(lines) else []
            if len(separators) != len(header) or not all(_SEPARATOR.fullmatch(cell) for cell in separators):
                raise _Incomplete("invalid_evidence_table")
            pos += 1
        yield table, header, None
        while pos < len(lines):
            raw = lines[pos]
            if fence and raw == "```":
                pos += 1
                break
            if not fence and not raw.startswith("|"):
                break
            cells = split(raw)
            pos += 1
            if len(cells) != len(header):
                raise _Incomplete("invalid_evidence_table")
            citation = EvidenceCitation(doc.file_id, doc.revision, pos, raw, source_url=doc.source_url)
            yield table, header, _Row(dict(zip(header, cells, strict=True)), citation)
        else:
            if fence:
                raise _Incomplete("invalid_evidence_table")
    if not found:
        raise _Incomplete("unsupported_document")


def _rank(row: _Row, version_field: str | None) -> int:
    if version_field is None:
        return 0
    value = row.values.get(version_field, "")
    if not _VERSION.fullmatch(value):
        raise _Incomplete("invalid_record_version")
    return int(value)


def _collect(
    snapshot: EvidenceSnapshot, table: str, key: str, required: set[str], version_field: str | None
) -> dict[str, _Row]:
    winners: dict[str, _Row] = {}
    conflicts: set[str] = set()
    found_table = False
    row_count = 0
    for doc in sorted(snapshot.documents, key=lambda d: d.file_id):
        for name, header, row in _tables(doc):
            if row is not None:
                row_count += 1
                if row_count > MAX_ROWS:
                    raise _Incomplete("budget_exceeded")
            if name != table:
                continue
            found_table = True
            if not required.issubset(header) or (version_field and version_field not in header):
                raise _Incomplete("missing_evidence_column")
            if row is None:
                continue
            identity = row.values[key]
            if not identity.strip() or identity != identity.strip():
                raise _Incomplete("invalid_record_key")
            version = _rank(row, version_field)
            previous = winners.get(identity)
            if previous is None or version > _rank(previous, version_field):
                winners[identity] = row
                conflicts.discard(identity)
            elif version == _rank(previous, version_field) and row.values != previous.values:
                conflicts.add(identity)
    if not found_table:
        raise _Incomplete("missing_evidence_table")
    if conflicts:
        raise _Incomplete("conflicting_records")
    return winners


def _execute(query: ExhaustiveQuery, snapshot: EvidenceSnapshot) -> ExhaustiveResult:
    required = {query.key, query.field}
    unit_column = f"{query.field}_unit"
    if query.operation == "sum":
        required.add(unit_column)
    rows = _collect(snapshot, query.table, query.key, required, query.version_field)
    right = {}
    if query.operation == "join":
        assert query.join_table and query.join_key and query.join_field
        right = _collect(
            snapshot, query.join_table, query.join_key, {query.join_key, query.join_field}, query.version_field
        )
    items: list[EvidenceItem] = []
    seen: set[str] = set()
    response_chars = 0
    total = Decimal(0)
    with localcontext() as context:
        context.prec = 48
        for identity, row in sorted(rows.items()):
            value = row.values[query.field]
            if not value.strip():
                raise _Incomplete("missing_evidence_value")
            values: tuple[str, ...]
            citations: tuple[EvidenceCitation, ...] = (row.citation,)
            if query.operation == "list":
                if value in seen:
                    continue
                seen.add(value)
                values = (value,)
            elif query.operation == "sum":
                if row.values[unit_column] != query.unit or not _AMOUNT.fullmatch(value):
                    raise _Incomplete("invalid_amount_or_unit")
                total += Decimal(value)
                values = (identity, value)
            else:
                assert query.join_field
                target = right.get(value)
                if target is None or not target.values[query.join_field].strip():
                    raise _Incomplete("unresolved_relationship")
                values = (identity, target.values[query.join_field])
                citations = (row.citation, target.citation)
            response_chars += sum(len(s) for s in values) + sum(
                len(c.quote) + len(c.file_id) + len(c.revision) + len(c.source_url or "") for c in citations
            )
            if len(items) >= MAX_RESULT_ITEMS or response_chars > MAX_RESPONSE_CHARS:
                raise _Incomplete("budget_exceeded")
            items.append(EvidenceItem(values, citations))
    if query.operation == "sum":
        return ExhaustiveResult("complete", items=tuple(items), total=format(total, "f"), unit=query.unit)
    return ExhaustiveResult("complete", items=tuple(items))


def execute_exhaustive_query(
    query: ExhaustiveQuery, snapshot: EvidenceSnapshot, revalidate: Callable[[EvidenceSnapshot], bool]
) -> ExhaustiveResult:
    _validate(query)
    if not snapshot.token or not snapshot.complete:
        return ExhaustiveResult("incomplete", "scope_unavailable")
    docs = snapshot.documents
    if (
        len(docs) > MAX_DOCUMENTS
        or any(len(doc.text) > MAX_DOCUMENT_CHARS for doc in docs)
        or sum(len(doc.text) for doc in docs) > MAX_SNAPSHOT_CHARS
    ):
        return ExhaustiveResult("incomplete", "budget_exceeded")
    if len({doc.file_id for doc in docs}) != len(docs) or not all(
        doc.indexed and doc.file_id and doc.revision for doc in docs
    ):
        return ExhaustiveResult("incomplete", "scope_unavailable")
    try:
        result = _execute(query, snapshot)
    except _Incomplete as exc:
        result = ExhaustiveResult("incomplete", str(exc))
    try:
        current = revalidate(snapshot)
    except Exception:
        current = False
    if not current:
        return ExhaustiveResult("incomplete", "scope_unavailable")
    return result
