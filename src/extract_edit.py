from __future__ import annotations

import shutil
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import duckdb

from src.duckdb_conn import _open_duckdb
from src.parquet_publish import atomic_publish


@contextmanager
def edit_extract(db_file: Path) -> Iterator[duckdb.DuckDBPyConnection]:
    wal = db_file.with_name(f"{db_file.name}.wal")
    with atomic_publish(db_file) as staged:
        staged_wal = staged.with_name(f"{staged.name}.wal")
        staged.unlink(missing_ok=True)
        staged_wal.unlink(missing_ok=True)
        if db_file.exists():
            shutil.copyfile(db_file, staged)
            if wal.exists():
                shutil.copyfile(wal, staged_wal)
        conn = _open_duckdb(str(staged))
        try:
            yield conn
            conn.execute("CHECKPOINT")
        finally:
            conn.close()
        wal.unlink(missing_ok=True)
