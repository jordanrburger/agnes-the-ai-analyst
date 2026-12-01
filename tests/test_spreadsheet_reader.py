from __future__ import annotations

from datetime import date

import pytest

from src.duckdb_conn import _open_duckdb
from src.ingest.spreadsheet import (
    SpreadsheetUnreadable,
    open_xlsx,
)
from tests.spreadsheet_fixtures import (
    LATE_TEXT_ROWS,
    write_blank_row_workbook,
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
    assert filled == LATE_TEXT_ROWS
    assert reader.fallback_columns == ("note",)
    assert conn.execute(f"SELECT sum(id) FROM {reader.relation}").fetchone()[0] == 19900


def test_dates_and_numbers_survive_mixed_columns(conn, tmp_path):
    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    sheet.append(["ordered_on", "quantity", "amount", "delivery_date", "code"])
    sheet.append([date(2024, 1, 2), None, 2, date(2024, 1, 4), "001"])
    sheet.append([None, None, None, None, None])
    sheet.append([date(2024, 1, 3), 7, "n/a", "unknown", "002"])
    path = tmp_path / "mixed.xlsx"
    book.save(path)

    reader = open_xlsx(conn, path)
    result = conn.sql(f"SELECT * FROM {reader.relation}")
    assert list(map(str, result.types)) == ["DATE", "DOUBLE", "VARCHAR", "VARCHAR", "VARCHAR"]
    assert result.fetchall() == [
        (date(2024, 1, 2), None, "2", "2024-01-04", "001"),
        (date(2024, 1, 3), 7.0, "n/a", "unknown", "002"),
    ]
    assert reader.fallback_columns == ("amount", "delivery_date")

    legacy = open_xlsx(conn, path, column_types=dict.fromkeys(result.columns, "VARCHAR"), legacy=True)
    assert conn.sql(f"SELECT ordered_on, quantity FROM {legacy.relation}").fetchall() == [
        ("45293", None),
        ("45294", "7"),
    ]


def test_only_fully_blank_rows_are_dropped(conn, tmp_path):
    reader = open_xlsx(conn, write_blank_row_workbook(tmp_path / "blank.xlsx"))
    assert conn.execute(f"SELECT id, name FROM {reader.relation} ORDER BY id NULLS LAST").fetchall() == [
        (1.0, "a"),
        (2.0, None),
        (5.0, "e"),
        (None, "d"),
    ]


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
