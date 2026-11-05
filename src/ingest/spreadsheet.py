from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

import duckdb

from src.sql_ident import quote_ident

logger = logging.getLogger(__name__)

LEGACY_XLS_REFUSAL = "Old .xls files cannot be loaded as a table; save as .xlsx or .csv"
TEXT_COLUMNS_NOTE = "Some columns could not be typed automatically, so every column was loaded as text."
UNREADABLE_XLSX_MESSAGE = (
    "This spreadsheet could not be read as a table. Check that it is a valid .xlsx file, "
    "or save the sheet as .csv and upload that instead."
)


class ExcelExtensionUnavailable(Exception):
    pass


class SpreadsheetUnreadable(Exception):
    pass


@dataclass(frozen=True)
class XlsxReader:
    relation: str
    columns_read_as_text: bool


def is_legacy_xls(ext: str | None) -> bool:
    return (ext or "").lower().lstrip(".") == "xls"


def _relation(path: Path | str, *, all_varchar: bool, sheet: str | None = None, empty_as_varchar: bool = False) -> str:
    quoted = str(path).replace("'", "''")
    options = ", stop_at_empty=false"
    if all_varchar:
        options += ", all_varchar=true"
    if empty_as_varchar:
        options += ", empty_as_varchar=true"
    if sheet is not None:
        quoted_sheet = sheet.replace("'", "''")
        options += f", sheet='{quoted_sheet}'"
    return f"(SELECT * FROM read_xlsx('{quoted}'{options}) WHERE list_count([COLUMNS(*)::VARCHAR]) > 0)"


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


def open_xlsx(conn, path: Path | str, *, sheet: str | None = None) -> XlsxReader:
    try:
        conn.execute("INSTALL excel; LOAD excel;")
    except Exception as exc:
        raise ExcelExtensionUnavailable(str(exc)) from exc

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
