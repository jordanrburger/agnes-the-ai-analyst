from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

import duckdb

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


def _relation(path: Path | str, *, all_varchar: bool) -> str:
    quoted = str(path).replace("'", "''")
    options = ", all_varchar=true" if all_varchar else ""
    return f"read_xlsx('{quoted}'{options})"


def _scan_completes(conn, relation: str) -> None:
    conn.execute(f"SELECT COUNT(*) FROM {relation}").fetchone()


def open_xlsx(conn, path: Path | str) -> XlsxReader:
    try:
        conn.execute("INSTALL excel; LOAD excel;")
    except Exception as exc:
        raise ExcelExtensionUnavailable(str(exc)) from exc

    typed = _relation(path, all_varchar=False)
    try:
        _scan_completes(conn, typed)
        return XlsxReader(relation=typed, columns_read_as_text=False)
    except duckdb.InvalidInputException:
        pass
    except duckdb.Error as exc:
        logger.warning("xlsx unreadable: %s", exc)
        raise SpreadsheetUnreadable(UNREADABLE_XLSX_MESSAGE) from exc

    as_text = _relation(path, all_varchar=True)
    try:
        _scan_completes(conn, as_text)
    except duckdb.Error as exc:
        logger.warning("xlsx unreadable even as text: %s", exc)
        raise SpreadsheetUnreadable(UNREADABLE_XLSX_MESSAGE) from exc
    return XlsxReader(relation=as_text, columns_read_as_text=True)
