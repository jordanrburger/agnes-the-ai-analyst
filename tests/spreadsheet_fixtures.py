from __future__ import annotations

from pathlib import Path

import duckdb
import pytest

from src.duckdb_conn import _open_duckdb

LATE_TEXT_ROWS = 200
LATE_TEXT_FIRST_FILLED = 150
LEGACY_XLS_MAGIC = bytes.fromhex("d0cf11e0a1b11ae1")


def write_xlsx(path: Path, select_sql: str) -> Path:
    conn = _open_duckdb(":memory:")
    try:
        try:
            conn.execute("INSTALL excel; LOAD excel;")
        except duckdb.Error:
            pytest.skip("DuckDB excel extension unavailable")
        conn.execute(f"COPY ({select_sql}) TO ? (FORMAT xlsx, HEADER true)", [str(path)])
    finally:
        conn.close()
    return path


def write_plain_workbook(path: Path) -> Path:
    return write_xlsx(path, "SELECT range AS id, 'name ' || range AS label FROM range(5)")


def write_late_text_workbook(path: Path) -> Path:
    import openpyxl

    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.append(["id", "note"])
    for row in range(LATE_TEXT_ROWS):
        sheet.append([row, row * 1.5 if row < LATE_TEXT_FIRST_FILLED else f"note {row}"])
    workbook.save(path)
    return path


def write_blank_row_workbook(path: Path) -> Path:
    import openpyxl

    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.append(["id", "name"])
    sheet.append([1, "a"])
    sheet.append([2, None])
    sheet.append([None, None])
    sheet.append([None, "d"])
    sheet.append([5, "e"])
    for row in range(7, 2000):
        sheet.cell(row=row, column=1).number_format = "0.00"
    workbook.save(path)
    return path


def write_legacy_xls(path: Path) -> Path:
    path.write_bytes(LEGACY_XLS_MAGIC + b"\x00" * 512)
    return path


def write_corrupt_xlsx(path: Path) -> Path:
    path.write_bytes(b"this is not a zip archive at all")
    return path
