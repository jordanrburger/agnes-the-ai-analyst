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
