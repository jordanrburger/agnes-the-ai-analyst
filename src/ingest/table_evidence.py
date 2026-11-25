from __future__ import annotations

import csv
import hashlib
import re
from pathlib import Path, PurePosixPath
from typing import Literal

from pydantic import BaseModel, ConfigDict, TypeAdapter

from src.ingest.reviewed_text_evidence import ReviewedTextEvidence
from src.ingest.workbook_evidence import MAX_WORKBOOK_EVIDENCE_BYTES, WorkbookEvidence, normalize_table_identifier

MAX_SOURCE_BYTES = 1024 * 1024
_MAX_COLUMNS = 128
_MAX_ROWS = 25_000
_MAX_LINE_CHARS = 2_048
_CSV_FIELD = r'(?:[^",]*|"(?:""|[^"])*")'
_CSV_RECORD = re.compile(rf"{_CSV_FIELD}(?:,{_CSV_FIELD})*")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


class NativeTextEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    kind: Literal["native_text"]
    source_sha256: str


class FlatTableRow(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    line: int
    quote: str
    cells: tuple[str, ...]


class FlatTableEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    kind: Literal["csv", "html"]
    source_sha256: str
    table: str
    headers: tuple[str, ...]
    rows: tuple[FlatTableRow, ...]


TableEvidence = WorkbookEvidence | NativeTextEvidence | FlatTableEvidence | ReviewedTextEvidence
TABLE_EVIDENCE_JSON: TypeAdapter[TableEvidence] = TypeAdapter(TableEvidence)
_SourceTable = tuple[str, list[str], list[tuple[int, str, list[str]]]]


def _csv_table(text: str, name: str) -> _SourceTable | None:
    lines = text.removesuffix("\n").split("\n")
    if len(lines) > _MAX_ROWS + 1:
        return None
    if any(not line or len(line) > _MAX_LINE_CHARS or not _CSV_RECORD.fullmatch(line) for line in lines):
        return None
    try:
        headers, *records = csv.reader(lines, strict=True)
    except csv.Error:
        return None
    return (
        name,
        headers,
        [(number, quote, cells) for number, (quote, cells) in enumerate(zip(lines[1:], records, strict=True), 2)],
    )


def _normalized_table(
    kind: Literal["csv", "html"], source: _SourceTable | None, digest: str
) -> FlatTableEvidence | None:
    if source is None:
        return None
    name, headers, rows = source
    table = normalize_table_identifier(name)
    canonical = [normalize_table_identifier(header) for header in headers]
    columns = tuple(header for header in canonical if header is not None)
    if table is None or not 0 < len(columns) == len(headers) <= _MAX_COLUMNS or len(set(columns)) != len(columns):
        return None
    if len(rows) > _MAX_ROWS or any(
        len(quote) > _MAX_LINE_CHARS or len(cells) != len(columns) for _, quote, cells in rows
    ):
        return None
    prepared = FlatTableEvidence(
        kind=kind,
        source_sha256=digest,
        table=table,
        headers=columns,
        rows=tuple(FlatTableRow(line=line, quote=quote, cells=tuple(cells)) for line, quote, cells in rows),
    )
    return prepared if len(prepared.model_dump_json().encode("utf-8")) <= MAX_WORKBOOK_EVIDENCE_BYTES else None


def read_text_table_evidence(path: Path, markdown: str, *, source_path: str | None) -> TableEvidence | None:
    suffix = path.suffix.lower()
    if suffix not in {".md", ".markdown", ".txt", ".csv", ".htm", ".html"}:
        return None
    with path.open("rb") as source:
        data = source.read(MAX_SOURCE_BYTES + 1)
    if len(data) > MAX_SOURCE_BYTES:
        return None
    try:
        text = data.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
    except UnicodeDecodeError:
        return None
    if _CONTROL.search(text):
        return None
    digest = hashlib.sha256(data).hexdigest()
    if suffix == ".csv":
        name = PurePosixPath(source_path or path.name).stem
        return _normalized_table("csv", _csv_table(text.removeprefix("\ufeff"), name), digest)
    if suffix in {".htm", ".html"}:
        from src.ingest.html_table_evidence import read_single_html_table

        return _normalized_table("html", read_single_html_table(text.removeprefix("\ufeff")), digest)
    if text == markdown:
        return NativeTextEvidence(kind="native_text", source_sha256=digest)
    return None
