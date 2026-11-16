from __future__ import annotations

import io
import re
import struct
import zipfile
from typing import Any

from src.artifacts.sheets.errors import (
    FORMULA_TOO_DEEP,
    INVALID_INPUT,
    INVALID_WORKBOOK,
    LIMIT,
    SheetInputError,
)

MAX_ROW = 1048576
MAX_COLUMN = 16384
MAX_ZIP_ENTRIES = 2000
MAX_CENTRAL_DIRECTORY_BYTES = 4 * 1024 * 1024
MAX_ENTRY_RATIO = 200
RATIO_FLOOR_BYTES = 1024 * 1024
MAX_TEXT_CHARS = 32767
MAX_FORMULA_CHARS = 2000
MAX_NESTING_DEPTH = 64
MAX_CELLS_PER_CALL = 5000
MAX_RANGE_CELLS = 10000
MAX_SHEET_NAME_CHARS = 31

DROPPED_FEATURES = (
    "charts",
    "data_validation",
    "comments",
    "pivot_tables",
    "tables",
    "external_links",
    "macros",
)

_EOCD = b"PK\x05\x06"
_EOCD_BYTES = 22
_EOCD_SEARCH_BYTES = _EOCD_BYTES + 65535
_ZIP64_LOCATOR = b"PK\x06\x07"
_ZIP64_LOCATOR_BYTES = 20
_ZIP64_EOCD = b"PK\x06\x06"
_ZIP64_EOCD_BYTES = 56
_CENTRAL_ENTRY = b"PK\x01\x02"
_CENTRAL_ENTRY_BYTES = 46
_CELL = re.compile(r"^\$?([A-Za-z]{1,3})\$?([0-9]{1,7})$")
_OPENERS = {"(": ")", "{": "}", "[": "]"}
_CLOSERS = frozenset(_OPENERS.values())


def _part_feature(name: str) -> str | None:
    if name.startswith(("xl/charts/", "xl/drawings/", "xl/chartsheets/")):
        return "charts"
    if name.startswith(("xl/threadedcomments/", "xl/persons/")) or re.match(r"^xl/comments[^/]*\.xml$", name):
        return "comments"
    if name.startswith(("xl/pivottables/", "xl/pivotcache/")):
        return "pivot_tables"
    if name.startswith("xl/tables/"):
        return "tables"
    if name.startswith("xl/externallinks/"):
        return "external_links"
    if name.endswith("vbaproject.bin") or name.startswith("xl/activex/") or name.startswith("xl/macrosheets/"):
        return "macros"
    return None


def ordered_features(found: set[str]) -> list[str]:
    return [feature for feature in DROPPED_FEATURES if feature in found]


def _unreadable() -> SheetInputError:
    return SheetInputError(INVALID_WORKBOOK, "The file is not a readable xlsx workbook.")


def _too_many_parts() -> SheetInputError:
    return SheetInputError(INVALID_WORKBOOK, f"The workbook has more than {MAX_ZIP_ENTRIES} parts.")


def _central_directory_end(xlsx: bytes) -> tuple[int, int, int]:
    tail_start = max(0, len(xlsx) - _EOCD_SEARCH_BYTES)
    found = bytes(xlsx[tail_start:]).rfind(_EOCD)
    if found < 0:
        raise _unreadable()
    eocd = tail_start + found
    if eocd + _EOCD_BYTES > len(xlsx):
        raise _unreadable()
    disk, start_disk, disk_entries, entries, size, offset = struct.unpack_from("<HHHHII", xlsx, eocd + 4)
    locator = eocd - _ZIP64_LOCATOR_BYTES
    if locator < 0 or bytes(xlsx[locator : locator + 4]) != _ZIP64_LOCATOR:
        if disk or start_disk or disk_entries != entries or 0xFFFF in (entries, disk_entries):
            raise _unreadable()
        if 0xFFFFFFFF in (size, offset) or offset + size != eocd:
            raise _unreadable()
        return eocd, entries, size
    locator_disk, record, disks = struct.unpack_from("<IQI", xlsx, locator + 4)
    if locator_disk or disks > 1 or record != locator - _ZIP64_EOCD_BYTES:
        raise _unreadable()
    if bytes(xlsx[record : record + 4]) != _ZIP64_EOCD:
        raise _unreadable()
    (
        record_size,
        _made,
        _needed,
        record_disk,
        record_start_disk,
        record_disk_entries,
        record_entries,
        record_size_cd,
        record_offset,
    ) = struct.unpack_from("<QHHIIQQQQ", xlsx, record + 4)
    if record_size != _ZIP64_EOCD_BYTES - 12 or record_disk or record_start_disk:
        raise _unreadable()
    if record_disk_entries != record_entries or record_offset + record_size_cd != record:
        raise _unreadable()
    for ordinary, wide, sentinel in (
        (disk_entries, record_entries, 0xFFFF),
        (entries, record_entries, 0xFFFF),
        (size, record_size_cd, 0xFFFFFFFF),
        (offset, record_offset, 0xFFFFFFFF),
    ):
        if ordinary not in (sentinel, wide):
            raise _unreadable()
    return record, record_entries, record_size_cd


def check_central_directory(xlsx: bytes) -> None:
    end, entries, size = _central_directory_end(xlsx)
    if entries > MAX_ZIP_ENTRIES:
        raise _too_many_parts()
    if size > MAX_CENTRAL_DIRECTORY_BYTES or size > end:
        raise SheetInputError(INVALID_WORKBOOK, "The workbook's list of parts is implausibly large.")
    position, count = end - size, 0
    while position < end:
        if position + _CENTRAL_ENTRY_BYTES > end or bytes(xlsx[position : position + 4]) != _CENTRAL_ENTRY:
            raise _unreadable()
        count += 1
        if count > MAX_ZIP_ENTRIES:
            raise _too_many_parts()
        name, extra, comment = struct.unpack_from("<HHH", xlsx, position + 28)
        position += _CENTRAL_ENTRY_BYTES + name + extra + comment
    if position != end or count != entries:
        raise _unreadable()


def precheck_xlsx(xlsx: bytes, limits: dict, *, size_limit_key: str = "max_sheet_import_bytes") -> None:
    if not isinstance(xlsx, (bytes, bytearray)) or not xlsx:
        raise SheetInputError(INVALID_WORKBOOK, "The file is empty.")
    max_bytes = int(limits[size_limit_key])
    if len(xlsx) > max_bytes:
        raise SheetInputError(LIMIT, f"The file is larger than {max_bytes} bytes.", limit=size_limit_key)
    check_central_directory(xlsx)


def inspect_xlsx(xlsx: bytes, limits: dict, *, size_limit_key: str = "max_sheet_import_bytes") -> list[str]:
    precheck_xlsx(xlsx, limits, size_limit_key=size_limit_key)
    try:
        archive = zipfile.ZipFile(io.BytesIO(xlsx))
        entries = archive.infolist()
    except (zipfile.BadZipFile, zipfile.LargeZipFile, OSError, ValueError, EOFError) as exc:
        raise SheetInputError(INVALID_WORKBOOK, "The file is not a readable xlsx workbook.") from exc
    if len(entries) > MAX_ZIP_ENTRIES:
        raise SheetInputError(INVALID_WORKBOOK, f"The workbook has more than {MAX_ZIP_ENTRIES} parts.")
    unpacked_limit = int(limits["max_sheet_unpacked_bytes"])
    total = 0
    names: set[str] = set()
    found: set[str] = set()
    for entry in entries:
        if entry.flag_bits & 0x1:
            raise SheetInputError(INVALID_WORKBOOK, "The workbook is encrypted.")
        if entry.file_size < 0 or entry.compress_size < 0:
            raise SheetInputError(INVALID_WORKBOOK, "The workbook has an invalid part.")
        if entry.file_size > RATIO_FLOOR_BYTES and (
            entry.compress_size == 0 or entry.file_size > MAX_ENTRY_RATIO * entry.compress_size
        ):
            raise SheetInputError(INVALID_WORKBOOK, "The workbook has a part that unpacks to an implausible size.")
        total += entry.file_size
        if total > unpacked_limit:
            raise SheetInputError(
                LIMIT,
                f"The workbook unpacks to more than {unpacked_limit} bytes.",
                limit="max_sheet_unpacked_bytes",
            )
        name = entry.filename.lstrip("/").lower()
        names.add(name)
        feature = _part_feature(name)
        if feature:
            found.add(feature)
    if "xl/workbook.xml" not in names or "[content_types].xml" not in names:
        raise SheetInputError(INVALID_WORKBOOK, "The file is not an xlsx workbook.")
    return ordered_features(found)


def parse_cell(address: Any) -> tuple[int, int]:
    if not isinstance(address, str):
        raise SheetInputError(INVALID_INPUT, "A cell address must be text like B7.")
    match = _CELL.match(address.strip())
    if not match:
        raise SheetInputError(INVALID_INPUT, f"{address[:20]!r} is not a cell address like B7.")
    letters, digits = match.group(1).upper(), match.group(2)
    column = 0
    for letter in letters:
        column = column * 26 + (ord(letter) - 64)
    row = int(digits)
    if not 1 <= row <= MAX_ROW or not 1 <= column <= MAX_COLUMN:
        raise SheetInputError(INVALID_INPUT, f"{address[:20]!r} is outside the sheet grid.")
    return row, column


def column_name(column: int) -> str:
    letters = ""
    while column > 0:
        column, rest = divmod(column - 1, 26)
        letters = chr(65 + rest) + letters
    return letters


def cell_name(row: int, column: int) -> str:
    return f"{column_name(column)}{row}"


def parse_range(range_a1: Any) -> tuple[int, int, int, int]:
    if not isinstance(range_a1, str) or not range_a1.strip():
        raise SheetInputError(INVALID_INPUT, "A range must be text like A1:C10.")
    parts = range_a1.strip().split(":")
    if len(parts) > 2:
        raise SheetInputError(INVALID_INPUT, f"{range_a1[:40]!r} is not a range like A1:C10.")
    first = parse_cell(parts[0])
    last = parse_cell(parts[-1])
    top, bottom = sorted((first[0], last[0]))
    left, right = sorted((first[1], last[1]))
    if (bottom - top + 1) * (right - left + 1) > MAX_RANGE_CELLS:
        raise SheetInputError(LIMIT, f"A range read covers at most {MAX_RANGE_CELLS} cells.", limit="range_cells")
    return top, left, bottom, right


def check_sheet_selector(sheet: Any) -> str | int:
    if isinstance(sheet, bool):
        raise SheetInputError(INVALID_INPUT, "A sheet is named by its tab name or its position.")
    if isinstance(sheet, int):
        if sheet < 0:
            raise SheetInputError(INVALID_INPUT, "A sheet position starts at 0.")
        return sheet
    if isinstance(sheet, str) and 0 < len(sheet) <= MAX_SHEET_NAME_CHARS:
        return sheet
    raise SheetInputError(INVALID_INPUT, "A sheet is named by its tab name or its position.")


def nesting_depth(formula: str) -> int:
    depth = 0
    deepest = 0
    in_string = False
    for char in formula:
        if in_string:
            if char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char in _OPENERS:
            depth += 1
            deepest = max(deepest, depth)
        elif char in _CLOSERS:
            depth = max(0, depth - 1)
    return deepest


def check_cell_input(text: Any) -> str:
    if not isinstance(text, str):
        raise SheetInputError(INVALID_INPUT, "A cell input must be text.")
    if "\x00" in text:
        raise SheetInputError(INVALID_INPUT, "A cell input cannot contain a NUL character.")
    try:
        text.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise SheetInputError(INVALID_INPUT, "A cell input must be valid Unicode text.") from exc
    if len(text) > MAX_TEXT_CHARS:
        raise SheetInputError(LIMIT, f"A cell holds at most {MAX_TEXT_CHARS} characters.", limit="cell_text_chars")
    if text.startswith("="):
        if nesting_depth(text) > MAX_NESTING_DEPTH:
            raise SheetInputError(
                FORMULA_TOO_DEEP, f"A formula nests brackets at most {MAX_NESTING_DEPTH} levels deep."
            )
        if len(text) > MAX_FORMULA_CHARS:
            raise SheetInputError(
                LIMIT, f"A formula holds at most {MAX_FORMULA_CHARS} characters.", limit="formula_chars"
            )
    return text


def check_cells(cells: Any) -> list[dict]:
    if not isinstance(cells, list) or not cells:
        raise SheetInputError(INVALID_INPUT, "Give at least one cell to write.")
    if len(cells) > MAX_CELLS_PER_CALL:
        raise SheetInputError(LIMIT, f"One write changes at most {MAX_CELLS_PER_CALL} cells.", limit="cells_per_call")
    out = []
    for cell in cells:
        if not isinstance(cell, dict):
            raise SheetInputError(INVALID_INPUT, "Each cell is an object with sheet, cell and input.")
        sheet = check_sheet_selector(cell.get("sheet"))
        row, column = parse_cell(cell.get("cell"))
        text = check_cell_input(cell.get("input"))
        out.append({"sheet": sheet, "row": row, "column": column, "input": text})
    return out


def check_diffs(diffs: Any, limits: dict) -> bytes:
    if not isinstance(diffs, (bytes, bytearray)) or not diffs:
        raise SheetInputError(INVALID_INPUT, "The change is empty.")
    cap = int(limits["max_sheet_diff_bytes"])
    if len(diffs) > cap:
        raise SheetInputError(LIMIT, f"One change is at most {cap} bytes.", limit="max_sheet_diff_bytes")
    return bytes(diffs)
