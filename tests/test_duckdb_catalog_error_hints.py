import duckdb
import pytest

from src.duckdb_conn import _open_duckdb


def test_missing_table_errors_do_not_enumerate_other_catalogs(tmp_path):
    conn = _open_duckdb(str(tmp_path / "a.duckdb"))
    try:
        assert conn.execute("SELECT current_setting('catalog_error_max_schemas')").fetchone()[0] == 0
        cursor = conn.cursor()
        assert cursor.execute("SELECT current_setting('catalog_error_max_schemas')").fetchone()[0] == 0
    finally:
        conn.close()


def test_read_only_open_carries_the_setting(tmp_path):
    path = str(tmp_path / "b.duckdb")
    _open_duckdb(path).close()
    conn = _open_duckdb(path, read_only=True)
    try:
        assert conn.execute("SELECT current_setting('catalog_error_max_schemas')").fetchone()[0] == 0
    finally:
        conn.close()


def test_a_missing_table_is_not_looked_up_in_other_attached_catalogs(tmp_path):
    other = tmp_path / "other.duckdb"
    seed = duckdb.connect(str(other))
    seed.execute("CREATE SCHEMA s")
    seed.execute("CREATE TABLE s.orders (x INTEGER)")
    seed.close()

    conn = _open_duckdb(str(tmp_path / "main.duckdb"))
    try:
        conn.execute("CREATE TABLE _meta (x INTEGER)")
        conn.execute(f"ATTACH '{other}' AS other (READ_ONLY)")

        with pytest.raises(duckdb.CatalogException) as cross:
            conn.execute("SELECT * FROM main.orders")
        assert "other." not in str(cross.value)

        with pytest.raises(duckdb.CatalogException) as same:
            conn.execute("SELECT * FROM _meta2")
        assert '"_meta"' in str(same.value)
    finally:
        conn.close()
