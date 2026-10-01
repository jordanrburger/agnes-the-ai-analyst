from __future__ import annotations

import duckdb
import pytest

from src.sql_ident import quote_literal


@pytest.mark.parametrize(
    ("value", "expected"),
    [("plain", "'plain'"), ("o'brien", "'o''brien'"), ("", "''"), ("''", "''''''")],
)
def test_quote_literal_doubles_single_quotes(value, expected):
    assert quote_literal(value) == expected


@pytest.mark.parametrize("value", ["plain", "o'brien", "", "x'); DROP TABLE t; --"])
def test_quote_literal_round_trips_through_duckdb(value):
    conn = duckdb.connect()
    try:
        assert conn.execute(f"SELECT {quote_literal(value)}").fetchone()[0] == value
    finally:
        conn.close()
