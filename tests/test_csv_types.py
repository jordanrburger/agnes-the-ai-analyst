from __future__ import annotations

import pytest

from src.duckdb_conn import _open_duckdb
from src.ingest.csv_types import csv_relation, exact_integer_types

DECIMAL = "DECIMAL(38,0)"
NINE_38 = "9" * 38
ONE_39 = "1" + "0" * 38


@pytest.fixture
def conn():
    c = _open_duckdb(":memory:")
    yield c
    c.close()


def _write(tmp_path, body, name="t.csv"):
    path = tmp_path / name
    path.write_text(body, encoding="utf-8")
    return path


def _load(conn, path, column="big", delim=None):
    relation, params = csv_relation(conn, path, delim=delim)
    sql = f"SELECT typeof({column}), {column}::VARCHAR FROM {relation}"
    return [(t, v) for t, v in conn.execute(sql, params).fetchall()]


@pytest.mark.parametrize(
    "values,expected_type,expected_text",
    [
        (["1234567890123456789", "9007199254740993", "18446744073709551615"], DECIMAL, None),
        (["-9223372036854775809", "5", "-9223372036854775808"], DECIMAL, None),
        ([NINE_38, "123"], DECIMAL, None),
        ([ONE_39, "123", "1" * 45], "VARCHAR", None),
        (["", "18446744073709551615", "", "9007199254740993", ""], DECIMAL, ["None", "18446744073709551615", "None", "9007199254740993", "None"]),
        (["100", "9223372036854775807", "-5"], "BIGINT", None),
    ],
)
def test_column_type_and_exact_values(conn, tmp_path, values, expected_type, expected_text):
    path = _write(tmp_path, "a,big\n" + "\n".join(f"{i},{v}" for i, v in enumerate(values)) + "\n")
    rows = _load(conn, path)
    assert {t for t, _ in rows if _ is not None} == {expected_type}
    if expected_text is None:
        expected_text = [v.lstrip("+") for v in values]
    assert [v if v is not None else "None" for _, v in rows] == expected_text


def test_plain_integers_need_no_override(conn, tmp_path):
    path = _write(tmp_path, "a,big\n1,100\n2,200\n")
    assert exact_integer_types(conn, path) == {}
    assert csv_relation(conn, path) == ("read_csv_auto(?)", [str(path)])


def test_real_decimals_stay_double(conn, tmp_path):
    path = _write(tmp_path, "a,big\n1,1.5\n2,18446744073709551615\n")
    assert exact_integer_types(conn, path) == {}
    assert {t for t, _ in _load(conn, path)} == {"DOUBLE"}


def test_only_the_column_with_a_huge_value_is_overridden(conn, tmp_path):
    path = _write(tmp_path, "a,big,price\n1,18446744073709551615,1.5\n2,5,2\n")
    assert exact_integer_types(conn, path) == {"big": DECIMAL}


def test_huge_value_after_the_sniffing_sample_loads(conn, tmp_path):
    rows = [f"{i},{i}" for i in range(25000)] + ["25000,12345678901234567890"]
    path = _write(tmp_path, "a,big\n" + "\n".join(rows) + "\n")
    relation, params = csv_relation(conn, path)
    assert conn.execute(f"SELECT any_value(typeof(big)), max(big)::VARCHAR, count(*) FROM {relation}", params).fetchone() == (
        DECIMAL,
        "12345678901234567890",
        25001,
    )


def test_tsv_delimiter_is_kept(conn, tmp_path):
    path = _write(tmp_path, "a\tbig\n1\t18446744073709551615\n2\t9007199254740993\n", "t.tsv")
    assert _load(conn, path, delim="\t") == [(DECIMAL, "18446744073709551615"), (DECIMAL, "9007199254740993")]


@pytest.mark.parametrize("header", ["it's", 'a"b', "x'); DROP TABLE t; --", 'q"); SELECT 1; --'])
def test_hostile_column_names_are_quoted(conn, tmp_path, header):
    escaped = '"' + header.replace('"', '""') + '"'
    path = _write(tmp_path, f"a,{escaped}\n1,18446744073709551615\n2,9007199254740993\n")
    assert exact_integer_types(conn, path) == {header: DECIMAL}
    relation, params = csv_relation(conn, path)
    column = '"' + header.replace('"', '""') + '"'
    assert conn.execute(f"SELECT {column}::VARCHAR FROM {relation} ORDER BY a", params).fetchall() == [
        ("18446744073709551615",),
        ("9007199254740993",),
    ]
