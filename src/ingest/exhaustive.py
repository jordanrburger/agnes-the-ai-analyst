from __future__ import annotations

import csv
import re
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal, localcontext
from typing import TYPE_CHECKING, Annotated, Literal

from pydantic import Field

if TYPE_CHECKING:
    from src.ingest.reviewed_text_evidence import ReviewedTextEvidence
    from src.ingest.table_evidence import FlatTableEvidence, TableEvidence
    from src.ingest.workbook_evidence import CellKind, WorkbookEvidence

MAX_DOCUMENTS = 256
MAX_COLLECTIONS = 8
MAX_DOCUMENT_CHARS = 1_000_000
MAX_SNAPSHOT_CHARS = 4_000_000
MAX_ROWS = 25_000
MAX_RESULT_ITEMS = 1_000
MAX_CITATION_CHARS = 2_048
MAX_RESPONSE_CHARS = 500_000
MAX_WHERE_VALUES = 32
MAX_WHERE_VALUE_CHARS = 128

WhereValue = Annotated[str, Field(min_length=1, max_length=MAX_WHERE_VALUE_CHARS)]
WhereValues = Annotated[tuple[WhereValue, ...], Field(min_length=1, max_length=MAX_WHERE_VALUES)]

_NAME = re.compile(r"[a-z][a-z0-9_]{0,63}")
_FENCE = re.compile(r"```agnes-evidence-v1 ([a-z][a-z0-9_]{0,63})")
_HEADING = re.compile(r"#{1,6} ([a-z][a-z0-9_]{0,63})")
_SEPARATOR = re.compile(r":?-{3,}:?")
_AMOUNT = re.compile(r"-?(?:0|[1-9][0-9]{0,23})(?:\.[0-9]{1,24})?")
_VERSION = re.compile(r"0|[1-9][0-9]{0,17}")


@dataclass(frozen=True)
class EvidenceDocument:
    file_id: str
    revision: str
    text: str
    indexed: bool = True
    source_url: str | None = None
    table_evidence: TableEvidence | None = None
    filename: str | None = None
    proof_required: bool = False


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
    unit_field: str | None = None
    where_field: str | None = None
    where_values: WhereValues | None = None


@dataclass(frozen=True)
class EvidenceCitation:
    file_id: str
    revision: str
    line: int
    quote: str
    source_url: str | None = None
    source_sha256: str | None = None
    sheet: str | None = None
    cells: tuple[str, ...] = ()
    filename: str | None = None


@dataclass(frozen=True)
class EvidenceItem:
    values: tuple[str, ...]
    citations: tuple[EvidenceCitation, ...]
    record_key_parts: Annotated[tuple[str, ...] | None, Field(exclude_if=lambda value: value is None)] = None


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
    citations: tuple[EvidenceCitation, ...]
    kinds: dict[str, CellKind] | None = None
    record_key_parts: tuple[str, ...] = ()

    def kind(self, field: str) -> CellKind:
        return self.kinds.get(field, "empty") if self.kinds is not None else "text"


def validate_exhaustive_collections(collection_ids: Sequence[str]) -> None:
    if isinstance(collection_ids, str) or not 1 <= len(collection_ids) <= MAX_COLLECTIONS:
        raise ValueError(f"select between one and {MAX_COLLECTIONS} Collections")
    if not all(isinstance(item, str) and item and len(item) <= 255 for item in collection_ids):
        raise ValueError("invalid Collection ID")


def validate_exhaustive_query(query: ExhaustiveQuery) -> None:
    if query.operation not in ("list", "sum", "join"):
        raise ValueError("unsupported exhaustive query operation")
    join_parts = (query.join_table, query.join_key, query.join_field)
    if query.operation == "join" and not all(join_parts):
        raise ValueError("join requires join_table, join_key and join_field")
    if query.operation != "join" and any(part is not None for part in join_parts):
        raise ValueError("unexpected join parameters")
    for name in (query.table, query.key, query.field, *join_parts, query.version_field, query.unit_field):
        if name is not None and not _NAME.fullmatch(name):
            raise ValueError("invalid evidence table or column name")
    validate_evidence_filter(query.where_field, query.where_values)
    if query.operation == "sum":
        if not query.unit or len(query.unit) > 32 or query.unit != query.unit.strip():
            raise ValueError("sum requires an explicit unit")
    elif query.unit is not None or query.unit_field is not None:
        raise ValueError("unexpected unit or unit column")


def validate_evidence_filter(field: str | None, values: Sequence[str] | None) -> None:
    if field is None and values is None:
        return
    if field is None or values is None:
        raise ValueError("selecting records requires where_field and where_values")
    if not _NAME.fullmatch(field):
        raise ValueError("invalid evidence filter column name")
    if (
        isinstance(values, str)
        or not 0 < len(values) <= MAX_WHERE_VALUES
        or any(
            not 0 < len(value) <= MAX_WHERE_VALUE_CHARS or value.strip() != value or not value.isprintable()
            for value in values
        )
    ):
        raise ValueError("invalid evidence filter values")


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
    evidence = doc.table_evidence
    if evidence is None and doc.proof_required:
        raise _Incomplete("unsupported_document")
    if evidence is not None:
        from src.ingest.table_evidence import FlatTableEvidence
        from src.ingest.workbook_evidence import WorkbookEvidence

        if isinstance(evidence, WorkbookEvidence):
            yield from _workbook_tables(doc, evidence)
            return
        if isinstance(evidence, FlatTableEvidence):
            yield from _flat_table(doc, evidence)
            return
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
            citation = EvidenceCitation(
                doc.file_id,
                doc.revision,
                pos,
                raw,
                source_url=doc.source_url,
                source_sha256=evidence.source_sha256 if evidence is not None else None,
                filename=doc.filename,
            )
            yield table, header, _Row(dict(zip(header, cells, strict=True)), (citation,))
        else:
            if fence:
                raise _Incomplete("invalid_evidence_table")
    if not found:
        raise _Incomplete("unsupported_document")


def _flat_table(doc: EvidenceDocument, table: FlatTableEvidence) -> Iterator[tuple[str, list[str], _Row | None]]:
    header = list(table.headers)
    yield table.table, header, None
    for row in table.rows:
        if len(row.cells) != len(header) or len(row.quote) > MAX_CITATION_CHARS:
            raise _Incomplete("invalid_evidence_table")
        citation = EvidenceCitation(
            doc.file_id,
            doc.revision,
            row.line,
            row.quote,
            source_url=doc.source_url,
            source_sha256=table.source_sha256,
            filename=doc.filename,
        )
        yield table.table, header, _Row(dict(zip(header, row.cells, strict=True)), (citation,))


def _reviewed_table(
    doc: EvidenceDocument, evidence: ReviewedTextEvidence, table: str
) -> Iterator[tuple[str, list[str], _Row | None]]:
    from src.ingest.reviewed_text_evidence import InvalidReviewedEvidence, MissingReviewedCoverage, reviewed_table_rows

    if evidence.prepared_sha256 != doc.revision:
        raise _Incomplete("invalid_evidence_table")
    try:
        headers, records = reviewed_table_rows(evidence, doc.text, table)
    except MissingReviewedCoverage:
        raise _Incomplete("missing_evidence_coverage") from None
    except InvalidReviewedEvidence:
        raise _Incomplete("invalid_evidence_table") from None
    header = list(headers)
    yield table, header, None
    lines = doc.text.split("\n")
    for row in records:
        citations = tuple(
            EvidenceCitation(
                doc.file_id,
                doc.revision,
                line,
                lines[line - 1],
                source_url=doc.source_url,
                source_sha256=evidence.source_sha256,
                filename=doc.filename,
            )
            for line in row.lines
        )
        yield (
            table,
            header,
            _Row(
                dict(zip(header, row.values, strict=True)),
                citations,
                dict(zip(header, row.kinds, strict=True)),
                row.record_key_parts,
            ),
        )


def _workbook_tables(doc: EvidenceDocument, workbook: WorkbookEvidence) -> Iterator[tuple[str, list[str], _Row | None]]:
    if workbook.status != "ready" or not workbook.sheets:
        raise _Incomplete("unsupported_workbook")
    for sheet in workbook.sheets:
        header = list(sheet.headers)
        yield sheet.name, header, None
        for row in sheet.rows:
            if len(row.cells) != len(header):
                raise _Incomplete("invalid_evidence_table")
            quote = " | ".join(f"{cell.reference}: {cell.value}" for cell in row.cells)
            if len(quote) > MAX_CITATION_CHARS:
                raise _Incomplete("budget_exceeded")
            citation = EvidenceCitation(
                doc.file_id,
                doc.revision,
                row.number,
                quote,
                source_url=doc.source_url,
                source_sha256=workbook.source_sha256,
                sheet=sheet.title,
                cells=tuple(cell.reference for cell in row.cells),
                filename=doc.filename,
            )
            pairs = list(zip(header, row.cells, strict=True))
            yield (
                sheet.name,
                header,
                _Row(
                    {key: cell.value for key, cell in pairs},
                    (citation,),
                    {key: cell.kind for key, cell in pairs},
                ),
            )


def _identity(row: _Row, field: str, reason: str) -> str:
    value = row.values.get(field, "")
    kind = row.kind(field)
    if not value.strip() or value != value.strip() or kind not in ("number", "text"):
        raise _Incomplete(reason)
    if kind == "number":
        if "." in value:
            value = value.rstrip("0").rstrip(".")
        return "0" if value == "-0" else value
    return value


def _rank(row: _Row, version_field: str | None) -> int:
    if version_field is None:
        return 0
    value = _identity(row, version_field, "invalid_record_version")
    if not _VERSION.fullmatch(value):
        raise _Incomplete("invalid_record_version")
    return int(value)


def _collect(
    snapshot: EvidenceSnapshot, table: str, key: str, required: set[str], version_field: str | None
) -> dict[str, _Row]:
    from src.ingest.reviewed_text_evidence import ReviewedTextEvidence

    winners: dict[str, _Row] = {}
    conflicts: set[str] = set()
    found_table = False
    row_count = 0
    for doc in sorted(snapshot.documents, key=lambda d: d.file_id):
        evidence = doc.table_evidence
        tables = _reviewed_table(doc, evidence, table) if isinstance(evidence, ReviewedTextEvidence) else _tables(doc)
        for name, header, row in tables:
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
            identity = _identity(row, key, "invalid_record_key")
            version = _rank(row, version_field)
            previous = winners.get(identity)
            if previous is not None and row.kind(key) != previous.kind(key):
                raise _Incomplete("conflicting_records")
            if previous is None or version > _rank(previous, version_field):
                winners[identity] = row
                conflicts.discard(identity)
            elif version == _rank(previous, version_field) and (
                row.values != previous.values or row.kinds != previous.kinds
            ):
                conflicts.add(identity)
    if not found_table:
        raise _Incomplete("missing_evidence_table")
    if conflicts:
        raise _Incomplete("conflicting_records")
    return winners


def _filter_rows(rows: dict[str, _Row], field: str, values: WhereValues) -> dict[str, _Row]:
    wanted = set(values)
    found: set[str] = set()
    selected = {}
    for key, row in rows.items():
        if row.values.get(field) == "":
            continue
        value = _identity(row, field, "invalid_evidence_filter_value")
        if value in wanted:
            selected[key] = row
            found.add(value)
    if found != wanted:
        raise _Incomplete("missing_evidence_filter_value")
    return selected


def _execute(query: ExhaustiveQuery, snapshot: EvidenceSnapshot) -> ExhaustiveResult:
    from src.ingest.reviewed_text_evidence import _RECORD_ID

    required = {query.key, query.field}
    unit_column = query.unit_field or f"{query.field}_unit"
    if query.operation == "sum":
        required.add(unit_column)
    if query.where_field is not None:
        required.add(query.where_field)
    rows = _collect(snapshot, query.table, query.key, required, query.version_field)
    if query.where_field is not None and query.where_values is not None:
        rows = _filter_rows(rows, query.where_field, query.where_values)
    right = {}
    if query.operation == "join":
        assert query.join_table and query.join_key and query.join_field
        right = _collect(
            snapshot, query.join_table, query.join_key, {query.join_key, query.join_field}, query.version_field
        )
    items: list[EvidenceItem] = []
    seen: set[str] = set()
    response_chars = 0
    display_chars = 0
    show_generated_key = query.operation != "list" and query.key == _RECORD_ID
    total = Decimal(0)
    with localcontext() as context:
        context.prec = 60
        for identity, row in sorted(rows.items()):
            value = row.values[query.field]
            if not value.strip() or row.kind(query.field) not in ("text", "number"):
                raise _Incomplete("missing_evidence_value")
            values: tuple[str, ...]
            citations = row.citations
            if query.operation == "list":
                if value in seen:
                    continue
                seen.add(value)
                values = (value,)
            elif query.operation == "sum":
                if (
                    row.values[unit_column] != query.unit
                    or not _AMOUNT.fullmatch(value)
                    or row.kind(unit_column) != "text"
                    or (row.kinds is not None and row.kind(query.field) != "number")
                ):
                    raise _Incomplete("invalid_amount_or_unit")
                total += Decimal(value)
                values = (identity, value)
            else:
                assert query.join_field and query.join_key
                target = right.get(_identity(row, query.field, "unresolved_relationship"))
                if (
                    target is None
                    or row.kind(query.field) != target.kind(query.join_key)
                    or target.kind(query.join_field) not in ("text", "number")
                    or not target.values[query.join_field].strip()
                ):
                    raise _Incomplete("unresolved_relationship")
                values = (identity, target.values[query.join_field])
                citations += target.citations
            record_key_parts = row.record_key_parts if show_generated_key else ()
            response_chars += sum(map(len, values)) + sum(
                len(c.quote)
                + len(c.file_id)
                + len(c.revision)
                + len(c.source_url or "")
                + len(c.source_sha256 or "")
                + len(c.sheet or "")
                + len(c.filename or "")
                + sum(map(len, c.cells))
                for c in citations
            )
            if len(items) >= MAX_RESULT_ITEMS or response_chars > MAX_RESPONSE_CHARS:
                raise _Incomplete("budget_exceeded")
            display_chars += sum(map(len, record_key_parts))
            items.append(EvidenceItem(values, citations, record_key_parts or None))
    if response_chars + display_chars > MAX_RESPONSE_CHARS:
        items = [replace(item, record_key_parts=None) for item in items]
    if query.operation == "sum":
        return ExhaustiveResult("complete", items=tuple(items), total=format(total, "f"), unit=query.unit)
    return ExhaustiveResult("complete", items=tuple(items))


def execute_exhaustive_query(
    query: ExhaustiveQuery, snapshot: EvidenceSnapshot, revalidate: Callable[[EvidenceSnapshot], bool]
) -> ExhaustiveResult:
    validate_exhaustive_query(query)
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
