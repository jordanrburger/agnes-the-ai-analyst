from __future__ import annotations

import pytest

from src.duckdb_conn import _open_duckdb
from src.ingest.spreadsheet import (
    LEGACY_XLS_REFUSAL,
    SpreadsheetUnreadable,
    is_legacy_xls,
    open_xlsx,
)
from tests.spreadsheet_fixtures import (
    LATE_TEXT_ROWS,
    write_corrupt_xlsx,
    write_late_text_workbook,
    write_plain_workbook,
)


@pytest.fixture
def conn():
    c = _open_duckdb(":memory:")
    yield c
    c.close()


def test_plain_workbook_keeps_inferred_types(conn, tmp_path):
    reader = open_xlsx(conn, write_plain_workbook(tmp_path / "plain.xlsx"))
    assert reader.columns_read_as_text is False
    types = [r[1] for r in conn.execute(f"DESCRIBE SELECT * FROM {reader.relation}").fetchall()]
    assert types == ["DOUBLE", "VARCHAR"]


def test_late_text_column_falls_back_to_text_and_keeps_every_row(conn, tmp_path):
    reader = open_xlsx(conn, write_late_text_workbook(tmp_path / "late.xlsx"))
    assert reader.columns_read_as_text is True
    rows, filled = conn.execute(f"SELECT COUNT(*), COUNT(note) FROM {reader.relation}").fetchone()
    assert rows == LATE_TEXT_ROWS
    assert filled == 50


def test_unreadable_workbook_raises_a_plain_error(conn, tmp_path):
    with pytest.raises(SpreadsheetUnreadable) as exc:
        open_xlsx(conn, write_corrupt_xlsx(tmp_path / "broken.xlsx"))
    assert "Failed to open zip" not in str(exc.value)
    assert ".xlsx" in str(exc.value)


def test_path_with_an_apostrophe_is_quoted(conn, tmp_path):
    folder = tmp_path / "it's here"
    folder.mkdir()
    reader = open_xlsx(conn, write_plain_workbook(folder / "plain.xlsx"))
    assert conn.execute(f"SELECT COUNT(*) FROM {reader.relation}").fetchone()[0] == 5


@pytest.mark.parametrize("ext,expected", [("xls", True), (".XLS", True), ("xlsx", False), ("csv", False)])
def test_is_legacy_xls(ext, expected):
    assert is_legacy_xls(ext) is expected


def test_legacy_refusal_message_is_plain():
    assert LEGACY_XLS_REFUSAL == "Old .xls files cannot be loaded as a table; save as .xlsx or .csv"
