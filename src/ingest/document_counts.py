from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from datetime import date
from pathlib import PurePath
from typing import Annotated, Any, Literal

import sqlalchemy as sa
from pydantic import ConfigDict, Field

from src.db_pg import bounded_statements, statement_budget_ms
from src.ingest.exhaustive import MAX_DOCUMENT_CHARS, MAX_DOCUMENTS, MAX_SNAPSHOT_CHARS
from src.ingest.exhaustive_snapshot import (
    PREPARED_TEXT_TYPES,
    QUERY_BUDGET_MS,
    DocumentEntry,
    SnapshotUnavailable,
    iter_authorized_inventory,
    prepared_bytes,
)

_DATE = re.compile(r"(?<!\d)(?:\d{4}[-_. /]\d{1,2}[-_. /]\d{1,2}|\d{1,2}[-_. /]\d{1,2}[-_. /]\d{4}|\d{8})(?!\d)")
_YEAR_FIRST = re.compile(r"(\d{4})([-_. ]?)(\d{2})\2(\d{2})")
_DAY_FIRST = re.compile(r"(\d{2})\.(\d{2})\.(\d{4})")
_WORD_COUNT_TYPES = PREPARED_TEXT_TYPES | {"log", "text"}


@dataclass(frozen=True)
class DocumentCountsQuery:
    __pydantic_config__ = ConfigDict(extra="forbid")

    name: Annotated[str, Field(min_length=1, max_length=255)] | None = None
    match: Literal["prefix", "exact"] = "exact"
    date_from: date | None = None
    date_to: date | None = None
    word: Annotated[str, Field(min_length=1, max_length=128)] | None = None


@dataclass(frozen=True)
class DocumentCountFile:
    file_id: str
    filename: str
    filename_date: date | None
    source_url: str | None
    sha256: str
    occurrences: int | None


@dataclass(frozen=True)
class DocumentCountsResult:
    status: Literal["complete", "incomplete"]
    reason: str | None = None
    inventory_files: int | None = None
    matched_files: int | None = None
    distinct_contents: int | None = None
    files_with_word: int | None = None
    total_occurrences: int | None = None
    by_month: dict[str, int] | None = None
    files: tuple[DocumentCountFile, ...] = ()


def _fold(value: str) -> str:
    return unicodedata.normalize("NFC", value).casefold()


def _filename_date(title: str) -> date | None:
    dates = set()
    for candidate in _DATE.finditer(title):
        token = candidate[0]
        if match := _YEAR_FIRST.fullmatch(token):
            year, _, month, day = match.groups()
        elif match := _DAY_FIRST.fullmatch(token):
            day, month, year = match.groups()
        else:
            return None
        try:
            dates.add(date(int(year), int(month), int(day)))
        except ValueError:
            return None
    return dates.pop() if len(dates) == 1 else None


def _word_character(char: str) -> bool:
    category = unicodedata.category(char)
    return category[0] in ("L", "M", "N") or category == "Pc"


def _occurrences(term: re.Pattern[str], text: str) -> int:
    text = _fold(text)
    return sum(
        (hit.start() == 0 or not _word_character(text[hit.start() - 1]))
        and (hit.end() == len(text) or not _word_character(text[hit.end()]))
        for hit in term.finditer(text)
    )


@dataclass(frozen=True)
class _Inventory:
    revisions: tuple[tuple[str, str], ...]
    managed: bool
    selected: tuple[tuple[DocumentEntry, date | None], ...]


class _IncompleteSelection(Exception):
    pass


def _select_inventory(principal: Any, collection_id: str, query: DocumentCountsQuery) -> _Inventory:
    name = None if query.name is None else _fold(query.name)
    selected: list[tuple[DocumentEntry, date | None]] = []
    revisions = []
    managed = False
    dated = query.date_from is not None or query.date_to is not None
    with closing(iter_authorized_inventory(principal, (collection_id,), False)) as entries:
        for entry in entries:
            if statement_budget_ms() == 0:
                raise _IncompleteSelection("budget_exceeded")
            revisions.append((entry.file_id, entry.sha256))
            managed = entry.proof_required
            if not entry.filename:
                raise SnapshotUnavailable
            suffix = PurePath(entry.filename).suffix
            title = entry.filename if suffix[1:].isdecimal() else entry.filename.removesuffix(suffix)
            candidate = _fold(title)
            if name is not None and not (candidate == name if query.match == "exact" else candidate.startswith(name)):
                continue
            day = _filename_date(title)
            if dated:
                if day is None:
                    raise _IncompleteSelection("unresolved_filename_date")
                if (query.date_from and day < query.date_from) or (query.date_to and day > query.date_to):
                    continue
            if not entry.indexed_revision:
                raise SnapshotUnavailable
            if len(selected) >= MAX_DOCUMENTS:
                raise _IncompleteSelection("budget_exceeded")
            selected.append((entry, day))
    return _Inventory(tuple(revisions), managed, tuple(selected))


def _count(inventory: _Inventory, term: re.Pattern[str] | None) -> DocumentCountsResult:
    rows: list[DocumentCountFile] = []
    chars = 0
    for entry, day in inventory.selected:
        occurrences = None
        if term is not None:
            if entry.file_type.lower() not in _WORD_COUNT_TYPES:
                return DocumentCountsResult("incomplete", "unsupported_document")
            text = prepared_bytes(entry).decode("utf-8-sig")
            chars += len(text)
            if chars > MAX_SNAPSHOT_CHARS or len(text) > MAX_DOCUMENT_CHARS:
                return DocumentCountsResult("incomplete", "budget_exceeded")
            occurrences = _occurrences(term, text)
        rows.append(
            DocumentCountFile(entry.file_id, entry.filename or "", day, entry.source_url, entry.sha256, occurrences)
        )
    rows.sort(key=lambda row: (row.filename_date or date.min, row.filename, row.file_id))
    return DocumentCountsResult(
        status="complete",
        inventory_files=len(inventory.revisions),
        matched_files=len(rows),
        distinct_contents=len({row.sha256 for row in rows}),
        files_with_word=sum(bool(row.occurrences) for row in rows) if term is not None else None,
        total_occurrences=sum(row.occurrences or 0 for row in rows) if term is not None else None,
        by_month=dict(Counter(row.filename_date.isoformat()[:7] for row in rows if row.filename_date)),
        files=tuple(rows),
    )


def run_document_counts(
    principal: Any,
    collection_id: str,
    query: DocumentCountsQuery,
    *,
    note_file_revisions: Callable[[tuple[tuple[str, str], ...]], None] | None = None,
    note_managed_file_revisions: Callable[[tuple[tuple[str, str], ...]], None] | None = None,
) -> DocumentCountsResult:
    bad_name = query.name is not None and not (0 < len(query.name) <= 255 and query.name.strip())
    if query.match not in ("exact", "prefix") or bad_name:
        raise ValueError("Provide a filename or prefix up to 255 characters")
    if query.date_from and query.date_to and query.date_to < query.date_from:
        raise ValueError("The end date must be on or after the start date")
    term = None
    if query.word is not None:
        word = _fold(query.word)
        if (
            len(query.word) > 128
            or not word
            or unicodedata.category(word[0]).startswith("M")
            or not all(_word_character(char) for char in word)
        ):
            raise ValueError("Provide one literal word of up to 128 characters")
        term = re.compile(re.escape(word))
    with bounded_statements(QUERY_BUDGET_MS):
        try:
            inventory = _select_inventory(principal, collection_id, query)
            result = _count(inventory, term)
            if term is not None and result.status == "complete":
                for entry, _ in inventory.selected:
                    prepared_bytes(entry)
            if _select_inventory(principal, collection_id, query) != inventory:
                raise SnapshotUnavailable
        except _IncompleteSelection as exc:
            return DocumentCountsResult("incomplete", str(exc))
        except (SnapshotUnavailable, OSError, UnicodeError, sa.exc.SQLAlchemyError):
            return DocumentCountsResult("incomplete", "scope_unavailable")
    if result.status == "complete" and inventory.revisions:
        note = note_managed_file_revisions if inventory.managed else note_file_revisions
        if note is not None:
            note(inventory.revisions)
    return result
