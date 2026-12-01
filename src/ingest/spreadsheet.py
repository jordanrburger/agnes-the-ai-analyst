from __future__ import annotations

import logging
import zipfile
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from functools import cached_property
from itertools import islice
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore
from typing import NotRequired, TypedDict
from uuid import uuid4

import duckdb

from src._subprocess_runner import SubprocessJobError, run_subprocess_job
from src.sql_ident import quote_ident

logger = logging.getLogger(__name__)

LEGACY_XLS_REFUSAL = "Old .xls files cannot be loaded as a table; save as .xlsx or .csv"
TEXT_COLUMNS_NOTE = "Some columns could not be typed automatically, so every column was loaded as text."
XLSX_EXTENSIONS = frozenset({"xlsx", "xlsm"})
XLSX_SCHEMAS_KEY = "xlsx_schemas"
XLSX_TYPING_NOTE_KEY = "xlsx_typing_note"
_XLSX_MAX_ROWS = 1_048_576
_XLSX_LOCAL_BYTES = 4 * 1024 * 1024
_XLSX_WORKERS = BoundedSemaphore(2)
UNREADABLE_XLSX_MESSAGE = (
    "This spreadsheet could not be read as a table. Check that it is a valid .xlsx file, "
    "or save the sheet as .csv and upload that instead."
)


class XlsxSchema(TypedDict):
    column_types: dict[str, str]
    legacy: bool
    sheet_name: NotRequired[str]
    single_sheet: NotRequired[bool]


class ExcelExtensionUnavailable(Exception):
    pass


class SpreadsheetUnreadable(Exception):
    pass


class SpreadsheetTypeMismatch(SpreadsheetUnreadable):
    pass


@dataclass(frozen=True)
class XlsxReader:
    relation: str
    columns_read_as_text: bool
    fallback_columns: tuple[str, ...] = ()


class XlsxWorkbook:
    def __init__(self, path: Path | str):
        self.path = Path(path)

    @cached_property
    def expanded_bytes(self) -> int:
        from src.ingest.convert import ooxml_size_violation

        with zipfile.ZipFile(self.path) as archive:
            members = archive.infolist()
            if ooxml_size_violation(members, self.path.suffix.lower()):
                raise SpreadsheetUnreadable("This spreadsheet exceeds the size limit for expanded workbook files.")
            return sum(member.file_size for member in members)

    @cached_property
    def open(self):
        from openpyxl import load_workbook

        book = load_workbook(self.path, read_only=True, data_only=True, keep_links=False)
        date_styles, duration_styles = book._date_formats, book._timedelta_formats
        book._date_formats, book._timedelta_formats = set(), set()
        return book, date_styles, duration_styles

    def close(self) -> None:
        opened = self.__dict__.get("open")
        if opened is not None:
            opened[0].close()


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
_ASCII_LOWER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")


def _temporal_value(cell, epoch, duration_styles):
    from openpyxl.styles.numbers import is_datetime
    from openpyxl.utils.datetime import from_excel

    value = cell.value
    style = cell._style_id
    try:
        if style in duration_styles:
            return from_excel(value, epoch, timedelta=True)
        parsed = from_excel(value, epoch)
    except (OverflowError, ValueError):
        return value
    format_kind = is_datetime(cell.number_format)
    if isinstance(parsed, time) and format_kind in ("date", "datetime"):
        parsed = datetime.combine(epoch.date(), parsed)
    if isinstance(parsed, datetime):
        if format_kind == "time":
            return parsed.time()
        if format_kind == "date" and parsed.time() == time():
            return parsed.date()
    return parsed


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


def _validate_column_types(conn, staging: str, previous: dict[str, str], inferred: dict[str, str]) -> None:
    checks = {}
    for name, kind in previous.items():
        if name not in inferred or kind == "VARCHAR":
            continue
        col = f"NULLIF({quote_ident(name)}, '')"
        invalid = f"TRY_CAST({col} AS {kind}) IS NULL"
        if kind == "DATE":
            invalid += f" OR CAST(TRY_CAST({col} AS TIMESTAMP) AS TIME) <> TIME '00:00:00'"
        if inferred[name] != kind or kind == "DATE":
            checks[name] = f"count_if({col} IS NOT NULL AND ({invalid})) > 0"
    if not checks:
        return
    result = conn.execute(f"SELECT {', '.join(checks.values())} FROM {staging}").fetchone()
    for name, invalid in zip(checks, result):
        if invalid:
            raise SpreadsheetTypeMismatch(
                f"Column {name!r} contains a value that does not fit its existing {previous[name]} type. "
                "Fix the column in the workbook and upload it again."
            )


def _match_column_types(names: list[str], previous: dict[str, str] | None) -> dict[str, str]:
    by_name = {name.translate(_ASCII_LOWER): kind for name, kind in (previous or {}).items()}
    return {name: by_name[key] for name in names if (key := name.translate(_ASCII_LOWER)) in by_name}


def _open_typed_xlsx(
    conn,
    path: Path | str,
    sheet: str | None,
    column_types: dict[str, str] | None,
    workbook: XlsxWorkbook,
) -> XlsxReader:
    import pyarrow as pa

    names = conn.sql(f"SELECT * FROM {_relation(path, all_varchar=True, sheet=sheet)}").columns
    coordinates = conn.sql(f"SELECT * FROM {_relation(path, all_varchar=True, sheet=sheet, header=False)}").columns
    observed: list[set[str]] = [set() for _ in names]
    staging_name = f"xlsx_{uuid4().hex}"
    staging = quote_ident(staging_name)
    batch_name = f"{staging_name}_batch"
    columns = ", ".join(f"{quote_ident(name)} VARCHAR" for name in names)
    conn.execute(f"CREATE TEMP TABLE {staging} ({columns})")
    book, date_styles, duration_styles = workbook.open
    temporal_styles = date_styles | duration_styles
    rows = _sheet_rows(book, sheet, names, coordinates)
    for batch in iter(lambda: list(islice(rows, max(1, 65536 // len(names)))), []):
        values: list[list[str | None]] = [[] for _ in names]
        for row in batch:
            if not any(cell.value is not None and cell.value != "" for cell in row):
                continue
            for cell, cell_types, column in zip(row, observed, values):
                value = cell.value
                if value is None or value == "":
                    column.append(value)
                    continue
                if type(value) in (int, float) and cell._style_id in temporal_styles:
                    value = _temporal_value(cell, book.epoch, duration_styles)
                cell_types.add(_CELL_TYPES.get(type(value), "VARCHAR"))
                column.append(f"{value.total_seconds()} seconds" if isinstance(value, timedelta) else str(value))
        chunk = pa.RecordBatch.from_arrays([pa.array(col, type=pa.string()) for col in values], names=names)
        conn.register(batch_name, chunk)
        try:
            conn.execute(f"INSERT INTO {staging} SELECT * FROM {quote_ident(batch_name)}")
        finally:
            conn.unregister(batch_name)

    inferred, fallback = _typed_columns(observed, names)
    previous = _match_column_types(names, column_types)
    types = inferred | previous
    if not set(types.values()) <= _XLSX_TYPES:
        raise SpreadsheetUnreadable(UNREADABLE_XLSX_MESSAGE)
    _validate_column_types(conn, staging, previous, inferred)
    projection = ", ".join(
        quote_ident(name)
        if kind == "VARCHAR"
        else f"CAST(NULLIF({quote_ident(name)}, '') AS {kind}) AS {quote_ident(name)}"
        for name, kind in types.items()
    )
    fallback = tuple(name for name in fallback if types[name] == "VARCHAR")
    return XlsxReader(f"(SELECT {projection} FROM {staging})", bool(fallback), fallback)


def _read_xlsx_sheet(
    conn, workbook: XlsxWorkbook, sheet: str | None, column_types: dict[str, str] | None, *, legacy: bool
) -> XlsxReader:
    if not legacy:
        return _open_typed_xlsx(conn, workbook.path, sheet, column_types, workbook)
    original = _open_legacy_xlsx(conn, workbook.path, sheet)
    actual = xlsx_column_types(conn, original.relation)
    matched = _match_column_types(list(actual), column_types)
    if all(actual[name] == kind for name, kind in matched.items()):
        if set(matched.values()) - {"VARCHAR"}:
            _open_typed_xlsx(conn, workbook.path, sheet, column_types, workbook)
        return original
    if column_types and set(column_types.values()) == {"VARCHAR"}:
        as_text = _relation(workbook.path, all_varchar=True, sheet=sheet)
        _scan_completes(conn, as_text)
        return XlsxReader(as_text, True)
    return _open_typed_xlsx(conn, workbook.path, sheet, column_types, workbook)


def _open_xlsx_in_worker(
    conn, workbook: XlsxWorkbook, sheet: str | None, column_types: dict[str, str] | None, *, legacy: bool
) -> XlsxReader:
    with _XLSX_WORKERS, TemporaryDirectory(prefix="agnes-xlsx-") as temp_dir:
        parquet = str(Path(temp_dir) / "sheet.parquet")
        try:
            result = run_subprocess_job(
                "src.ingest.xlsx_worker",
                {
                    "path": str(workbook.path.resolve()),
                    "sheet": sheet,
                    "column_types": column_types,
                    "legacy": legacy,
                    "parquet": parquet,
                },
                timeout_sec=180,
            )
        except SubprocessJobError as exc:
            logger.warning("xlsx worker failed: %s", exc)
            raise SpreadsheetUnreadable(
                "This spreadsheet could not be read within the ingest resource limits."
            ) from exc
        if result.get("incompatible"):
            raise SpreadsheetTypeMismatch(result["incompatible"])
        if result.get("unreadable"):
            raise SpreadsheetUnreadable(result["unreadable"])
        staging = quote_ident(f"xlsx_{uuid4().hex}")
        conn.execute(f"CREATE TEMP TABLE {staging} AS SELECT * FROM read_parquet(?)", [parquet])
    fallback = tuple(result["fallback_columns"])
    return XlsxReader(staging, result["columns_read_as_text"], fallback)


def open_xlsx(
    conn,
    path: Path | str,
    *,
    sheet: str | None = None,
    column_types: dict[str, str] | None = None,
    legacy: bool = False,
    workbook: XlsxWorkbook | None = None,
) -> XlsxReader:
    try:
        conn.execute("INSTALL excel; LOAD excel;")
    except duckdb.Error as exc:
        raise ExcelExtensionUnavailable(str(exc)) from exc

    try:
        book = workbook if workbook is not None else XlsxWorkbook(path)
        try:
            if book.expanded_bytes > _XLSX_LOCAL_BYTES:
                return _open_xlsx_in_worker(conn, book, sheet, column_types, legacy=legacy)
            return _read_xlsx_sheet(conn, book, sheet, column_types, legacy=legacy)
        finally:
            if workbook is None:
                book.close()
    except SpreadsheetUnreadable:
        raise
    except Exception as exc:
        logger.warning("xlsx unreadable: %s", exc)
        raise SpreadsheetUnreadable(UNREADABLE_XLSX_MESSAGE) from exc


def xlsx_column_types(conn, relation: str) -> dict[str, str]:
    result = conn.sql(f"SELECT * FROM {relation}")
    return dict(zip(result.columns, map(str, result.types)))


def fallback_columns_note(columns: tuple[str, ...], *, sheet: str | None = None) -> str:
    names = ", ".join(repr(name if len(name) <= 48 else f"{name[:47]}…") for name in columns[:10])
    if len(columns) > 10:
        names += f" and {len(columns) - 10} more columns"
    location = f" in sheet {sheet!r}" if sheet is not None else ""
    return f"Loaded {names} as text{location} because of mixed types."
