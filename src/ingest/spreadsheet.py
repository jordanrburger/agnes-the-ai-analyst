from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from itertools import islice
from pathlib import Path
from typing import TypedDict
from uuid import uuid4

import duckdb

from src.sql_ident import quote_ident

logger = logging.getLogger(__name__)

LEGACY_XLS_REFUSAL = "Old .xls files cannot be loaded as a table; save as .xlsx or .csv"
TEXT_COLUMNS_NOTE = "Some columns could not be typed automatically, so every column was loaded as text."
XLSX_EXTENSIONS = frozenset({"xlsx", "xlsm"})
XLSX_SCHEMAS_KEY = "xlsx_schemas"
XLSX_TYPING_NOTE_KEY = "xlsx_typing_note"
_XLSX_MAX_ROWS = 1_048_576
UNREADABLE_XLSX_MESSAGE = (
    "This spreadsheet could not be read as a table. Check that it is a valid .xlsx file, "
    "or save the sheet as .csv and upload that instead."
)


class XlsxSchema(TypedDict):
    column_types: dict[str, str]
    legacy: bool


class ExcelExtensionUnavailable(Exception):
    pass


class SpreadsheetUnreadable(Exception):
    pass


@dataclass(frozen=True)
class XlsxReader:
    relation: str
    columns_read_as_text: bool
    fallback_columns: tuple[str, ...] = ()


def is_legacy_xls(ext: str | None) -> bool:
    return (ext or "").lower().lstrip(".") == "xls"


def _relation(
    path: Path | str,
    *,
    all_varchar: bool,
    sheet: str | None = None,
    empty_as_varchar: bool = False,
    header: bool | None = None,
) -> str:
    quoted = str(path).replace("'", "''")
    options = ", stop_at_empty=false"
    if all_varchar:
        options += ", all_varchar=true"
    if empty_as_varchar:
        options += ", empty_as_varchar=true"
    if header is not None:
        options += f", header={str(header).lower()}"
    if sheet is not None:
        quoted_sheet = sheet.replace("'", "''")
        options += f", sheet='{quoted_sheet}'"
    return f"(SELECT * FROM read_xlsx('{quoted}'{options}) WHERE concat(*COLUMNS(*)) <> '')"


def _scan_completes(conn, relation: str) -> None:
    conn.execute(f"SELECT COUNT(*) FROM {relation}").fetchone()


def _typed_scan_completes(conn, relation: str) -> bool:
    try:
        _scan_completes(conn, relation)
    except duckdb.InvalidInputException:
        return False
    except duckdb.Error as exc:
        logger.warning("xlsx unreadable: %s", exc)
        raise SpreadsheetUnreadable(UNREADABLE_XLSX_MESSAGE) from exc
    return True


def _numbers_read_as_text(conn, inferred: str, retried: str) -> bool:
    try:
        inferred_types = {row[0]: row[1] for row in conn.execute(f"DESCRIBE SELECT * FROM {inferred}").fetchall()}
        as_text = [
            quote_ident(row[0])
            for row in conn.execute(f"DESCRIBE SELECT * FROM {retried}").fetchall()
            if row[1] == "VARCHAR" and inferred_types.get(row[0]) != "VARCHAR"
        ]
        if not as_text:
            return False
        checks = ", ".join(f"COUNT(TRY_CAST({col} AS DOUBLE)) > 0" for col in as_text)
        return any(conn.execute(f"SELECT {checks} FROM {retried}").fetchone())
    except duckdb.Error as exc:
        logger.warning("xlsx retry with empty cells as text not checked: %s", exc)
        return True


def _open_legacy_xlsx(conn, path: Path | str, sheet: str | None) -> XlsxReader:
    typed = _relation(path, all_varchar=False, sheet=sheet)
    if _typed_scan_completes(conn, typed):
        return XlsxReader(relation=typed, columns_read_as_text=False)
    retried = _relation(path, all_varchar=False, sheet=sheet, empty_as_varchar=True)
    if _typed_scan_completes(conn, retried) and not _numbers_read_as_text(conn, typed, retried):
        return XlsxReader(relation=retried, columns_read_as_text=False)

    as_text = _relation(path, all_varchar=True, sheet=sheet)
    try:
        _scan_completes(conn, as_text)
    except duckdb.Error as exc:
        logger.warning("xlsx unreadable even as text: %s", exc)
        raise SpreadsheetUnreadable(UNREADABLE_XLSX_MESSAGE) from exc
    return XlsxReader(relation=as_text, columns_read_as_text=True)


_CELL_TYPES = {
    str: "VARCHAR",
    bool: "BOOLEAN",
    int: "DOUBLE",
    float: "DOUBLE",
    date: "DATE",
    datetime: "TIMESTAMP",
    time: "TIME",
    timedelta: "INTERVAL",
}
_XLSX_TYPES = frozenset(_CELL_TYPES.values())
_DATE_TYPES = {"DATE", "TIMESTAMP"}


def _cell_type(cell, date_format) -> str:
    value_type = _CELL_TYPES.get(type(cell.value), "VARCHAR")
    if value_type == "TIMESTAMP" and date_format(cell.number_format) == "date" and cell.value.time() == time():
        return "DATE"
    return value_type


def _sheet_rows(workbook, sheet: str | None, names: list[str], coordinates: list[str]):
    from openpyxl.utils.cell import coordinate_to_tuple

    worksheet = workbook[sheet] if sheet is not None else workbook.worksheets[0]
    row, first_col = coordinate_to_tuple(coordinates[0])
    worksheet.reset_dimensions()
    rows = worksheet.iter_rows(
        min_row=row, min_col=first_col, max_col=first_col + len(names) - 1, max_row=_XLSX_MAX_ROWS
    )
    if names != coordinates:
        next(rows, None)
        yield from rows
        return
    first = next(rows, None)
    if first is not None and not all(cell.data_type == "s" and cell.value == name for cell, name in zip(first, names)):
        yield first
    yield from rows


def _typed_columns(observed: list[set[str]], names: list[str]) -> tuple[dict[str, str], tuple[str, ...]]:
    typed = {}
    fallback = []
    for name, types in zip(names, observed):
        if len(types) == 1:
            typed[name] = next(iter(types))
        elif types == _DATE_TYPES:
            typed[name] = "TIMESTAMP"
        else:
            typed[name] = "VARCHAR"
            if types:
                fallback.append(name)
    return typed, tuple(fallback)


def _open_typed_xlsx(
    conn,
    path: Path | str,
    sheet: str | None,
    column_types: dict[str, str] | None,
) -> XlsxReader:
    import pyarrow as pa
    from openpyxl import load_workbook
    from openpyxl.styles.numbers import is_datetime

    names = conn.sql(f"SELECT * FROM {_relation(path, all_varchar=True, sheet=sheet)}").columns
    coordinates = conn.sql(f"SELECT * FROM {_relation(path, all_varchar=True, sheet=sheet, header=False)}").columns
    observed: list[set[str]] = [set() for _ in names]
    staging_name = f"xlsx_{uuid4().hex}"
    staging = quote_ident(staging_name)
    batch_name = f"{staging_name}_batch"
    columns = ", ".join(f"{quote_ident(name)} VARCHAR" for name in names)
    conn.execute(f"CREATE TEMP TABLE {staging} ({columns})")
    workbook = load_workbook(str(path), read_only=True, data_only=True, keep_links=False)
    try:
        rows = _sheet_rows(workbook, sheet, names, coordinates)
        for batch in iter(lambda: list(islice(rows, max(1, 65536 // len(names)))), []):
            values: list[list[str | None]] = [[] for _ in names]
            for row in batch:
                if not any(cell.value is not None and cell.value != "" for cell in row):
                    continue
                for cell, cell_types, column in zip(row, observed, values):
                    value = cell.value
                    if value is None or value == "":
                        column.append(None)
                        continue
                    cell_type = _cell_type(cell, is_datetime)
                    cell_types.add(cell_type)
                    if cell_type == "DATE" and isinstance(value, datetime):
                        value = value.date()
                    column.append(f"{value.total_seconds()} seconds" if isinstance(value, timedelta) else str(value))
            chunk = pa.RecordBatch.from_arrays([pa.array(col, type=pa.string()) for col in values], names=names)
            conn.register(batch_name, chunk)
            try:
                conn.execute(f"INSERT INTO {staging} SELECT * FROM {quote_ident(batch_name)}")
            finally:
                conn.unregister(batch_name)
    finally:
        workbook.close()

    inferred, fallback = _typed_columns(observed, names)
    types = {name: (column_types or {}).get(name, inferred[name]) for name in names}
    if not set(types.values()) <= _XLSX_TYPES:
        raise SpreadsheetUnreadable(UNREADABLE_XLSX_MESSAGE)
    projection = ", ".join(
        f"CAST({quote_ident(name)} AS {kind}) AS {quote_ident(name)}" for name, kind in types.items()
    )
    fallback = tuple(name for name in fallback if types[name] == "VARCHAR")
    return XlsxReader(f"(SELECT {projection} FROM {staging})", bool(fallback), fallback)


def open_xlsx(
    conn,
    path: Path | str,
    *,
    sheet: str | None = None,
    column_types: dict[str, str] | None = None,
    legacy: bool = False,
) -> XlsxReader:
    try:
        conn.execute("INSTALL excel; LOAD excel;")
    except duckdb.Error as exc:
        raise ExcelExtensionUnavailable(str(exc)) from exc

    try:
        if legacy:
            reader = _open_legacy_xlsx(conn, path, sheet)
            actual = xlsx_column_types(conn, reader.relation)
            if all(actual.get(name, kind) == kind for name, kind in (column_types or {}).items()):
                return reader
        return _open_typed_xlsx(conn, path, sheet, column_types)
    except SpreadsheetUnreadable:
        raise
    except Exception as exc:
        logger.warning("xlsx unreadable: %s", exc)
        raise SpreadsheetUnreadable(UNREADABLE_XLSX_MESSAGE) from exc


def xlsx_column_types(conn, relation: str) -> dict[str, str]:
    result = conn.sql(f"SELECT * FROM {relation}")
    return dict(zip(result.columns, map(str, result.types)))


def fallback_columns_note(columns: tuple[str, ...]) -> str:
    names = ", ".join(repr(name) for name in columns)
    return f"Loaded as text because of mixed types: {names}."
