from __future__ import annotations

import os
import shutil
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import duckdb

from src.duckdb_conn import _open_duckdb
from src.parquet_publish import atomic_publish

_SET_ASIDE_SUFFIX = ".prev"


def _db_identity(db_file: Path) -> str | None:
    try:
        st = db_file.stat()
    except FileNotFoundError:
        return None
    return f"{st.st_ino}-{st.st_mtime_ns}-{st.st_size}"


def _set_aside_path(wal: Path, identity: str) -> Path:
    return wal.with_name(f"{wal.name}.{identity}{_SET_ASIDE_SUFFIX}")


def _restore_wal(set_aside: Path, wal: Path, db_file: Path) -> None:
    identity = _db_identity(db_file)
    if identity is not None and set_aside == _set_aside_path(wal, identity) and not wal.exists():
        os.replace(set_aside, wal)
    else:
        set_aside.unlink(missing_ok=True)


def _recover_set_aside_wal(db_file: Path, wal: Path) -> None:
    for set_aside in wal.parent.glob(f"{wal.name}.*{_SET_ASIDE_SUFFIX}"):
        _restore_wal(set_aside, wal, db_file)


def _set_aside_wal(db_file: Path, wal: Path) -> Path | None:
    identity = _db_identity(db_file)
    if not wal.exists():
        return None
    if identity is None:
        wal.unlink(missing_ok=True)
        return None
    set_aside = _set_aside_path(wal, identity)
    os.replace(wal, set_aside)
    return set_aside


@contextmanager
def edit_extract(db_file: Path) -> Iterator[duckdb.DuckDBPyConnection]:
    wal = db_file.with_name(f"{db_file.name}.wal")
    _recover_set_aside_wal(db_file, wal)
    set_aside = None
    try:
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
            set_aside = _set_aside_wal(db_file, wal)
    except BaseException:
        if set_aside is not None:
            _restore_wal(set_aside, wal, db_file)
        raise
    if set_aside is not None:
        set_aside.unlink(missing_ok=True)
