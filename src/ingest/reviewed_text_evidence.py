from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from src.ingest.workbook_evidence import MAX_WORKBOOK_EVIDENCE_BYTES

_MANIFEST_DIRECTORY = "document-evidence"
_MAX_MANIFEST_BYTES = 4 * 1024 * 1024
_MAX_DOCUMENTS = 256
_MAX_TABLES = 32
_MAX_COLUMNS = 128
_MAX_ROWS = 25_000
_MAX_LINE_CHARS = 2_048
_MAX_PLANNING_BYTES = 4_096
_MAX_PLANNING_TABLES = 8
_MAX_PLANNING_COLUMNS = 24
_RECORD_ID = "record_id"
_SHA256_PATTERN = r"^[0-9a-f]{64}$"
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")

_Name = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,63}$")]
_Sha256 = Annotated[str, StringConstraints(pattern=_SHA256_PATTERN)]
_ScopeId = Annotated[str, StringConstraints(min_length=1, max_length=255)]
_Line = Annotated[int, Field(ge=1, le=MAX_WORKBOOK_EVIDENCE_BYTES)]
_Start = Annotated[int, Field(ge=0, lt=_MAX_LINE_CHARS)]
_End = Annotated[int, Field(ge=1, le=_MAX_LINE_CHARS)]
_Span = tuple[_Line, _Start, _End]
_RecordSpans = Annotated[tuple[_Span, ...], Field(min_length=1, max_length=_MAX_COLUMNS)]
_Records = Annotated[tuple[_RecordSpans, ...], Field(max_length=_MAX_ROWS)]
_Coverage = Annotated[dict[_Name, _Records], Field(min_length=1, max_length=_MAX_TABLES)]
_Kind = Literal["text", "number"]


class InvalidReviewedEvidence(ValueError):
    pass


class MissingReviewedCoverage(InvalidReviewedEvidence):
    pass


class _TableDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    columns: Annotated[tuple[_Name, ...], Field(min_length=1, max_length=_MAX_COLUMNS)]
    numeric: Annotated[tuple[_Name, ...], Field(max_length=_MAX_COLUMNS)] = ()
    key: Annotated[tuple[_Name, ...], Field(max_length=_MAX_COLUMNS)] = ()

    @property
    def headers(self) -> tuple[str, ...]:
        return (*self.columns, _RECORD_ID) if self.key else self.columns

    @model_validator(mode="after")
    def _validate_columns(self) -> Self:
        columns = set(self.columns)
        if (
            len(columns) != len(self.columns)
            or not set(self.numeric) <= columns
            or len(set(self.numeric)) != len(self.numeric)
            or not set(self.key) <= columns
            or len(set(self.key)) != len(self.key)
            or (self.key and (_RECORD_ID in columns or len(columns) == _MAX_COLUMNS))
        ):
            raise ValueError("Invalid reviewed table columns")
        return self


class _PlanningTable(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    title: Annotated[str, StringConstraints(min_length=1, max_length=80)]
    key: _Name
    columns: Annotated[
        dict[_Name, Annotated[str, StringConstraints(min_length=1, max_length=160)]],
        Field(min_length=1, max_length=_MAX_PLANNING_COLUMNS),
    ]

    @model_validator(mode="after")
    def _validate_public_columns(self) -> Self:
        if self.key not in self.columns:
            raise ValueError("The planning key must be a published column")
        if any(value != value.strip() or not value.isprintable() for value in (self.title, *self.columns.values())):
            raise ValueError("Planning labels must be printable single-line text")
        return self


class _ManifestBody(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    version: Annotated[int, Field(ge=1, le=1)]
    connection_id: _ScopeId
    collection_id: _ScopeId
    tables: Annotated[dict[_Name, _TableDefinition], Field(min_length=1, max_length=_MAX_TABLES)]
    documents: Annotated[dict[_Sha256, _Coverage], Field(min_length=1, max_length=_MAX_DOCUMENTS)]
    planning: dict[_Name, _PlanningTable] = Field(default_factory=dict, max_length=_MAX_PLANNING_TABLES)

    @model_validator(mode="after")
    def _validate_coverage(self) -> Self:
        if any(set(coverage) - self.tables.keys() for coverage in self.documents.values()):
            raise ValueError("Coverage refers to an undeclared table")
        if sum(len(rows) for coverage in self.documents.values() for rows in coverage.values()) > _MAX_ROWS:
            raise ValueError("Reviewed manifest exceeds the record limit")
        return self


@dataclass(frozen=True)
class ReviewManifest:
    manifest_sha256: str
    tables: Mapping[str, _TableDefinition]
    documents: Mapping[str, Mapping[str, _Records]]
    _planning_json: bytes = b"{}"


class _CoveredTable(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    name: _Name
    definition: _TableDefinition
    rows: _Records


class ReviewedTextEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    kind: Literal["reviewed_text"]
    manifest_sha256: _Sha256
    source_sha256: _Sha256
    prepared_sha256: _Sha256
    tables: Annotated[tuple[_CoveredTable, ...], Field(min_length=1, max_length=_MAX_TABLES)]

    @model_validator(mode="after")
    def _validate_tables(self) -> Self:
        if len({table.name for table in self.tables}) != len(self.tables):
            raise ValueError("Reviewed tables must be unique")
        if sum(len(table.rows) for table in self.tables) > _MAX_ROWS:
            raise ValueError("Reviewed evidence exceeds the record limit")
        return self


@dataclass(frozen=True)
class ReviewedTextRecord:
    values: tuple[str, ...]
    kinds: tuple[_Kind, ...]
    lines: tuple[int, ...]


def _encode_planning(body: _ManifestBody) -> bytes:
    if sum(len(table.columns) for table in body.planning.values()) > _MAX_PLANNING_COLUMNS:
        raise ValueError("Reviewed planning schema exceeds the column limit")
    schema = {}
    for name, table in body.planning.items():
        definition = body.tables.get(name)
        if definition is None or not set(table.columns).issubset(definition.headers):
            raise ValueError("Reviewed planning schema refers to undeclared evidence")
        if definition.key and table.key != _RECORD_ID and definition.key != (table.key,):
            raise ValueError("Reviewed planning key does not match the record key")
        schema[name] = {
            "title": table.title,
            "key": table.key,
            "columns": [
                {"name": column, "description": description, "numeric": column in definition.numeric}
                for column, description in table.columns.items()
            ],
        }
    raw = json.dumps(schema, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(raw) > _MAX_PLANNING_BYTES:
        raise ValueError("Reviewed planning schema exceeds the size limit")
    return raw


def load_review_manifest(data_dir: Path, digest: str, connection_id: str, collection_id: str) -> ReviewManifest:
    from src.ingest.docling_batch import _directory, _regular_input, _unique_object

    if re.fullmatch(_SHA256_PATTERN, digest) is None:
        raise InvalidReviewedEvidence("Invalid reviewed manifest digest")
    try:
        with _directory(data_dir.resolve(strict=True) / _MANIFEST_DIRECTORY) as directory:
            with _regular_input(directory, f"{digest}.json", _MAX_MANIFEST_BYTES) as source:
                raw = source.read(_MAX_MANIFEST_BYTES + 1)
    except (OSError, RuntimeError, ValueError):
        raise InvalidReviewedEvidence("The approved reviewed manifest cannot be read") from None
    if len(raw) > _MAX_MANIFEST_BYTES or hashlib.sha256(raw).hexdigest() != digest:
        raise InvalidReviewedEvidence("The reviewed manifest does not match its approved digest")
    try:
        json.loads(raw, object_pairs_hook=_unique_object)
        body = _ManifestBody.model_validate_json(raw)
        planning = _encode_planning(body)
    except (ValueError, RecursionError):
        raise InvalidReviewedEvidence("Invalid reviewed manifest") from None
    if body.connection_id != connection_id or body.collection_id != collection_id:
        raise InvalidReviewedEvidence("The reviewed manifest belongs to another source scope")
    return ReviewManifest(
        digest,
        MappingProxyType(body.tables),
        MappingProxyType({revision: MappingProxyType(tables) for revision, tables in body.documents.items()}),
        planning,
    )


def reviewed_query_schema(manifest: ReviewManifest) -> dict[str, dict]:
    return json.loads(manifest._planning_json)


def _text_digest(text: str) -> str:
    if len(text) > MAX_WORKBOOK_EVIDENCE_BYTES or _CONTROL.search(text):
        raise InvalidReviewedEvidence("Invalid prepared text for reviewed evidence")
    try:
        encoded = text.encode("utf-8")
    except UnicodeError:
        raise InvalidReviewedEvidence("Invalid prepared text for reviewed evidence") from None
    if len(encoded) > MAX_WORKBOOK_EVIDENCE_BYTES:
        raise InvalidReviewedEvidence("Prepared text exceeds the reviewed evidence size limit")
    return hashlib.sha256(encoded).hexdigest()


def _canonical_key(value: str, kind: _Kind) -> str:
    if kind == "number":
        normalized = value.rstrip("0").rstrip(".") if "." in value else value
        return "0" if normalized == "-0" else normalized
    return value


def _table_rows(table: _CoveredTable, text_lines: list[str]) -> tuple[tuple[str, ...], tuple[ReviewedTextRecord, ...]]:
    from src.ingest.exhaustive import _AMOUNT

    definition = table.definition
    numeric = set(definition.numeric)
    kinds: tuple[_Kind, ...] = tuple("number" if name in numeric else "text" for name in definition.columns)
    key_indices = tuple(definition.columns.index(name) for name in definition.key)
    records = []
    budget = MAX_WORKBOOK_EVIDENCE_BYTES
    for spans in table.rows:
        if len(spans) != len(kinds):
            raise InvalidReviewedEvidence("Reviewed record does not match its table columns")
        values = []
        for (line, start, end), kind in zip(spans, kinds, strict=True):
            if line > len(text_lines):
                raise InvalidReviewedEvidence("Reviewed span is outside the prepared text")
            quote = text_lines[line - 1]
            if not start < end <= len(quote) <= _MAX_LINE_CHARS:
                raise InvalidReviewedEvidence("Reviewed span is outside the prepared text")
            value = quote[start:end]
            if value.strip() != value or not value or (kind == "number" and not _AMOUNT.fullmatch(value)):
                raise InvalidReviewedEvidence("Reviewed span is incompatible with its column type")
            values.append(value)
        if key_indices:
            values.append(
                json.dumps(
                    [_canonical_key(values[i], kinds[i]) for i in key_indices],
                    ensure_ascii=False,
                    separators=(",", ":"),
                )
            )
        lines = tuple(sorted({line for line, _, _ in spans}))
        budget -= sum(map(len, values)) + sum(len(text_lines[line - 1]) for line in lines)
        if budget < 0:
            raise InvalidReviewedEvidence("Reviewed table exceeds the evidence size limit")
        records.append(ReviewedTextRecord(tuple(values), (*kinds, "text") if key_indices else kinds, lines))
    return definition.headers, tuple(records)


def reviewed_text_evidence(manifest: ReviewManifest, source_sha256: str, markdown: str) -> ReviewedTextEvidence | None:
    coverage = manifest.documents.get(source_sha256)
    if coverage is None:
        return None
    evidence = ReviewedTextEvidence(
        kind="reviewed_text",
        manifest_sha256=manifest.manifest_sha256,
        source_sha256=source_sha256,
        prepared_sha256=_text_digest(markdown),
        tables=tuple(
            _CoveredTable(name=name, definition=manifest.tables[name], rows=rows) for name, rows in coverage.items()
        ),
    )
    if len(evidence.model_dump_json().encode("utf-8")) > MAX_WORKBOOK_EVIDENCE_BYTES:
        raise InvalidReviewedEvidence("Reviewed document evidence exceeds the size limit")
    text_lines = markdown.split("\n")
    for table in evidence.tables:
        _table_rows(table, text_lines)
    return evidence


def reviewed_table_rows(
    evidence: ReviewedTextEvidence, text: str, table: str
) -> tuple[tuple[str, ...], tuple[ReviewedTextRecord, ...]]:
    if _text_digest(text) != evidence.prepared_sha256:
        raise InvalidReviewedEvidence("Reviewed evidence does not match the prepared revision")
    selected = next((coverage for coverage in evidence.tables if coverage.name == table), None)
    if selected is None:
        raise MissingReviewedCoverage("The reviewed revision has no coverage for the requested table")
    return _table_rows(selected, text.split("\n"))
