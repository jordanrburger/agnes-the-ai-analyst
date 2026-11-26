"""Scalar evidence from an XLSX with one contiguous table per visible worksheet.

The first populated row supplies the column names. Empty cells inside the
table retain their positions. Numeric cells retain the stored decimal value,
including the serial for a date-formatted number. Sheets with unknown layout
or values that require calculation make the workbook unsupported.
"""

from __future__ import annotations

import hashlib
import io
import posixpath
import re
import unicodedata
import zipfile
import zlib
from datetime import datetime, time
from decimal import Decimal
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit
from xml.etree.ElementTree import Element, ParseError

from defusedxml.ElementTree import fromstring
from defusedxml.common import DefusedXmlException
from pydantic import BaseModel, ConfigDict

MAX_WORKBOOK_EVIDENCE_BYTES = 1024 * 1024
_MAX_ARCHIVE_BYTES = 32 * 1024 * 1024
_MAX_XML_BYTES = 8 * 1024 * 1024
_MAX_SHEETS = 64
_MAX_COLUMNS = 128
_MAX_CELL_CHARS = 2_048
_MAX_EXCEL_ROW = 1_048_576
_MAX_EXCEL_COLUMN = 16_384
_SPREADSHEET = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_OFFICE_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PACKAGE_REL = "{http://schemas.openxmlformats.org/package/2006/relationships}"
_CELL_REF = re.compile(r"([A-Z]{1,3})([1-9][0-9]{0,6})")
_NAME = re.compile(r"[a-z][a-z0-9_]{0,63}")
_UNSIGNED = re.compile(r"[0-9]{1,8}")
_NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]{1,3})?")
_IDENTIFIER_FORMAT = re.compile(r"0{2,64}")
_ESCAPED = re.compile(r"_x([0-9A-Fa-f]{4})_")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")

CellKind = Literal["text", "number", "date", "boolean", "empty"]


class WorkbookCell(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    reference: str
    value: str
    kind: CellKind


class WorkbookRow(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    number: int
    cells: tuple[WorkbookCell, ...]


class WorkbookSheet(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    name: str
    title: str
    headers: tuple[str, ...]
    rows: tuple[WorkbookRow, ...]


class WorkbookEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    source_sha256: str
    status: Literal["ready", "unsupported"]
    sheets: tuple[WorkbookSheet, ...] = ()


class _UnsupportedWorkbook(ValueError):
    pass


def _integer(value: str | None) -> int:
    if value is None or not _UNSIGNED.fullmatch(value):
        raise _UnsupportedWorkbook
    return int(value)


def normalize_table_identifier(value: str) -> str | None:
    ascii_name = unicodedata.normalize("NFKD", value.casefold()).encode("ascii", "ignore").decode("ascii")
    name = re.sub(r"[^a-z0-9]+", "_", ascii_name).strip("_")
    return name if _NAME.fullmatch(name) else None


def _name(value: str) -> str:
    name = normalize_table_identifier(value)
    if name is None:
        raise _UnsupportedWorkbook
    return name


def _parse_xml(archive: zipfile.ZipFile, name: str, tag: str) -> Element:
    with archive.open(name) as part:
        content = part.read(_MAX_XML_BYTES + 1)
    if len(content) > _MAX_XML_BYTES:
        raise _UnsupportedWorkbook
    node = fromstring(content, forbid_dtd=True)
    if node.tag != tag:
        raise _UnsupportedWorkbook
    return node


def _workbook_relationships(archive: zipfile.ZipFile, members: set[str]) -> dict[str, tuple[str, str]]:
    workbook_relations = "xl/_rels/workbook.xml.rels"
    if workbook_relations not in members:
        raise _UnsupportedWorkbook
    workbook_links: dict[str, tuple[str, str]] = {}
    for path in sorted(name for name in members if name.endswith(".rels")):
        root = _parse_xml(archive, path, _PACKAGE_REL + "Relationships")
        for child in root:
            if child.tag != _PACKAGE_REL + "Relationship" or child.get("TargetMode", "Internal") != "Internal":
                raise _UnsupportedWorkbook
            target = child.attrib["Target"]
            url = urlsplit(target)
            if url.scheme or url.netloc or url.query or url.fragment or "\\" in target or "%" in target:
                raise _UnsupportedWorkbook
            if path != workbook_relations:
                continue
            key = child.attrib["Id"]
            part = posixpath.normpath(url.path.lstrip("/") if url.path.startswith("/") else f"xl/{url.path}")
            if key in workbook_links or not part.startswith("xl/") or part not in members:
                raise _UnsupportedWorkbook
            workbook_links[key] = (child.attrib["Type"], part)
    return workbook_links


def _linked_part(links: dict[str, tuple[str, str]], kind: str) -> str | None:
    names = [part for rel_type, part in links.values() if rel_type == f"{_OFFICE_REL}/{kind}"]
    if len(names) > 1:
        raise _UnsupportedWorkbook
    return names[0] if names else None


def _string(node: Element) -> str:
    if len(node) == 1 and node[0].tag == _SPREADSHEET + "t" and not len(node[0]):
        text = node[0].text or ""
    else:
        pieces: list[str] = []
        for run in node:
            if run.tag != _SPREADSHEET + "r":
                raise _UnsupportedWorkbook
            content = run.findall(_SPREADSHEET + "t")
            if (
                len(content) != 1
                or len(content[0])
                or any(part.tag not in {_SPREADSHEET + "rPr", _SPREADSHEET + "t"} for part in run)
            ):
                raise _UnsupportedWorkbook
            pieces.append(content[0].text or "")
        text = "".join(pieces)
    if "_x" in text:
        text = _ESCAPED.sub(lambda found: chr(int(found[1], 16)), text)
        text = text.encode("utf-16-le", "surrogatepass").decode("utf-16-le")
    if len(text) > _MAX_CELL_CHARS or _CONTROL.search(text):
        raise _UnsupportedWorkbook
    return text


def _shared_strings(archive: zipfile.ZipFile, path: str | None) -> tuple[str, ...]:
    if path is None:
        return ()
    root = _parse_xml(archive, path, _SPREADSHEET + "sst")
    if any(child.tag != _SPREADSHEET + "si" for child in root):
        raise _UnsupportedWorkbook
    return tuple(_string(child) for child in root)


def _number_styles(archive: zipfile.ZipFile, path: str | None) -> tuple[str | None, ...]:
    from openpyxl.styles.numbers import BUILTIN_FORMATS

    if path is None:
        return ("General",)
    root = _parse_xml(archive, path, _SPREADSHEET + "styleSheet")
    custom: dict[int, str] = {}
    for part in root.findall(f"{_SPREADSHEET}numFmts/{_SPREADSHEET}numFmt"):
        identifier = _integer(part.attrib["numFmtId"])
        if identifier in custom or identifier < 164:
            raise _UnsupportedWorkbook
        custom[identifier] = part.attrib["formatCode"]
    styles: list[str | None] = []
    for style in root.findall(f"{_SPREADSHEET}cellXfs/{_SPREADSHEET}xf"):
        number_format = _integer(style.get("numFmtId", "0"))
        styles.append(custom.get(number_format, BUILTIN_FORMATS.get(number_format)))
    return tuple(styles) or ("General",)


def _decimal(value: str) -> str:
    if len(value) > 128 or not _NUMBER.fullmatch(value):
        raise _UnsupportedWorkbook
    number = Decimal(value)
    exponent = number.as_tuple().exponent
    if not isinstance(exponent, int) or abs(exponent) > 128 or abs(number.adjusted()) > 128:
        raise _UnsupportedWorkbook
    return format(number, "f")


def _cell_value(cell: Element, strings: tuple[str, ...], number_styles: tuple[str | None, ...]) -> tuple[CellKind, str]:
    from openpyxl.styles.numbers import is_date_format

    if cell.find(_SPREADSHEET + "f") is not None or "cm" in cell.attrib or "vm" in cell.attrib:
        raise _UnsupportedWorkbook
    kind = cell.get("t", "n")
    value_node = cell.find(_SPREADSHEET + "v")
    inline = cell.find(_SPREADSHEET + "is")
    if (
        len(cell) > 1
        or (len(cell) == 1 and value_node is None and inline is None)
        or (value_node is not None and len(value_node))
    ):
        raise _UnsupportedWorkbook
    if kind == "inlineStr":
        if value_node is not None:
            raise _UnsupportedWorkbook
        return ("text", _string(inline)) if inline is not None else ("empty", "")
    if inline is not None or kind not in {"n", "s", "b", "d"}:
        raise _UnsupportedWorkbook
    value = value_node.text if value_node is not None else None
    if value is None:
        if kind == "n":
            return "empty", ""
        raise _UnsupportedWorkbook
    if kind == "s":
        return "text", strings[_integer(value)]
    if kind == "b":
        if value not in {"0", "1"}:
            raise _UnsupportedWorkbook
        return "boolean", "true" if value == "1" else "false"
    if kind == "d":
        if len(value) > 64:
            raise _UnsupportedWorkbook
        if value[2:3] == ":":
            time.fromisoformat(value)
        else:
            datetime.fromisoformat(value)
        return "date", value
    format_code = number_styles[_integer(cell.get("s", "0"))]
    if format_code is None:
        raise _UnsupportedWorkbook
    number = _decimal(value)
    if _IDENTIFIER_FORMAT.fullmatch(format_code):
        integral, _, fractional = number.partition(".")
        if not integral.isdigit() or fractional.strip("0"):
            raise _UnsupportedWorkbook
        return "text", integral.zfill(len(format_code))
    return ("date" if any(is_date_format(section) for section in format_code.split(";")) else "number"), number


def _worksheet(
    archive: zipfile.ZipFile,
    part: str,
    title: str,
    strings: tuple[str, ...],
    number_styles: tuple[str | None, ...],
    budget: int,
) -> WorkbookSheet:
    from openpyxl.utils.cell import column_index_from_string, get_column_letter

    root = _parse_xml(archive, part, _SPREADSHEET + "worksheet")
    if any(root.find(_SPREADSHEET + tag) is not None for tag in ("mergeCells", "pivotTableParts", "tableParts")) or any(
        column.get("hidden", "0") not in {"0", "false"}
        for column in root.findall(f"{_SPREADSHEET}cols/{_SPREADSHEET}col")
    ):
        raise _UnsupportedWorkbook
    data = root.findall(_SPREADSHEET + "sheetData")
    if len(data) != 1:
        raise _UnsupportedWorkbook
    headers: tuple[str, ...] = ()
    header_text: tuple[str, ...] = ()
    columns: range = range(0)
    rows: list[WorkbookRow] = []
    previous_row = 0
    previous_populated: int | None = None
    for row in data[0]:
        if row.tag != _SPREADSHEET + "row" or row.get("hidden", "0") not in {"0", "false"}:
            raise _UnsupportedWorkbook
        number = _integer(row.attrib["r"])
        if not previous_row < number <= _MAX_EXCEL_ROW:
            raise _UnsupportedWorkbook
        previous_row = number
        values: dict[int, WorkbookCell] = {}
        previous_column = 0
        for cell in row:
            reference = cell.attrib["r"]
            coordinate = _CELL_REF.fullmatch(reference)
            if cell.tag != _SPREADSHEET + "c" or coordinate is None or int(coordinate[2]) != number:
                raise _UnsupportedWorkbook
            column_index = column_index_from_string(coordinate[1])
            if not previous_column < column_index <= _MAX_EXCEL_COLUMN:
                raise _UnsupportedWorkbook
            previous_column = column_index
            kind, value = _cell_value(cell, strings, number_styles)
            if kind != "empty" and value:
                values[column_index] = WorkbookCell(reference=reference, value=value, kind=kind)
        if not values:
            continue
        if previous_populated is not None and previous_populated + 1 != number:
            raise _UnsupportedWorkbook
        previous_populated = number
        if not headers:
            columns = range(min(values), max(values) + 1)
            if (
                len(columns) != len(values)
                or len(columns) > _MAX_COLUMNS
                or any(v.kind != "text" for v in values.values())
            ):
                raise _UnsupportedWorkbook
            header_text = tuple(values[column].value.strip().casefold() for column in columns)
            headers = tuple(_name(text) for text in header_text)
            if len(set(headers)) != len(headers):
                raise _UnsupportedWorkbook
            continue
        if any(column not in columns for column in values):
            raise _UnsupportedWorkbook
        cells = tuple(
            values[column]
            if column in values
            else WorkbookCell(reference=f"{get_column_letter(column)}{number}", value="", kind="empty")
            for column in columns
        )
        if (
            len(values) == len(columns)
            and all(cell.kind == "text" for cell in cells)
            and (tuple(cell.value.strip().casefold() for cell in cells) == header_text)
        ):
            raise _UnsupportedWorkbook
        projection = WorkbookRow(number=number, cells=cells)
        budget -= len(projection.model_dump_json().encode("utf-8"))
        if budget < 0:
            raise _UnsupportedWorkbook
        rows.append(projection)
    if not headers:
        raise _UnsupportedWorkbook
    return WorkbookSheet(name=_name(title), title=title, headers=headers, rows=tuple(rows))


def _workbook(archive: zipfile.ZipFile, digest: str) -> WorkbookEvidence:
    from src.ingest.convert import ooxml_size_violation

    members = archive.infolist()
    names = set(archive.namelist())
    if (
        len(members) != len(names)
        or sum(part.file_size for part in members) > _MAX_ARCHIVE_BYTES
        or ooxml_size_violation(members, ".xlsx")
    ):
        raise _UnsupportedWorkbook
    links = _workbook_relationships(archive, names)
    workbook = _parse_xml(archive, "xl/workbook.xml", _SPREADSHEET + "workbook")
    sheets = workbook.findall(f"{_SPREADSHEET}sheets/{_SPREADSHEET}sheet")
    if not 0 < len(sheets) <= _MAX_SHEETS or _linked_part(links, "externalLink"):
        raise _UnsupportedWorkbook
    strings = _shared_strings(archive, _linked_part(links, "sharedStrings"))
    number_styles = _number_styles(archive, _linked_part(links, "styles"))
    projected: list[WorkbookSheet] = []
    seen_names: set[str] = set()
    seen_parts: set[str] = set()
    remaining = MAX_WORKBOOK_EVIDENCE_BYTES
    for sheet in sheets:
        relation, path = links[sheet.attrib[f"{{{_OFFICE_REL}}}id"]]
        title = sheet.attrib["name"]
        if (
            sheet.get("state", "visible") != "visible"
            or relation != f"{_OFFICE_REL}/worksheet"
            or path in seen_parts
            or len(title) > 31
            or _CONTROL.search(title)
        ):
            raise _UnsupportedWorkbook
        projection = _worksheet(archive, path, title, strings, number_styles, remaining)
        if projection.name in seen_names:
            raise _UnsupportedWorkbook
        seen_names.add(projection.name)
        seen_parts.add(path)
        remaining -= len(projection.model_dump_json().encode("utf-8"))
        if remaining < 0:
            raise _UnsupportedWorkbook
        projected.append(projection)
    evidence = WorkbookEvidence(source_sha256=digest, status="ready", sheets=tuple(projected))
    if len(evidence.model_dump_json().encode("utf-8")) > MAX_WORKBOOK_EVIDENCE_BYTES:
        raise _UnsupportedWorkbook
    return evidence


def read_workbook_evidence(path: Path) -> WorkbookEvidence:
    with path.open("rb") as source:
        content = source.read(_MAX_ARCHIVE_BYTES + 1)
        digest = hashlib.sha256(content)
        if len(content) > _MAX_ARCHIVE_BYTES:
            for block in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(block)
            return WorkbookEvidence(source_sha256=digest.hexdigest(), status="unsupported")
    checksum = digest.hexdigest()
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            return _workbook(archive, checksum)
    except (
        DefusedXmlException,
        EOFError,
        ImportError,
        IndexError,
        KeyError,
        ParseError,
        RuntimeError,
        ValueError,
        zipfile.BadZipFile,
        zlib.error,
    ):
        return WorkbookEvidence(source_sha256=checksum, status="unsupported")
