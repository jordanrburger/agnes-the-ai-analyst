from __future__ import annotations

import logging
import os
import re
import shutil
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import duckdb

from src.duckdb_conn import _open_duckdb
from src.parquet_publish import atomic_publish

logger = logging.getLogger(__name__)

_SET_ASIDE_SUFFIX = ".prev"
_SET_ASIDE_IDENTITY = re.compile(r"(?:0|[1-9][0-9]*)-(?:0|-?[1-9][0-9]*)-(?:0|[1-9][0-9]*)", re.ASCII)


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
        _discard_set_aside_wal(set_aside)


def _recover_set_aside_wal(db_file: Path, wal: Path) -> None:
    identity = _db_identity(db_file)
    if identity is not None:
        current = _set_aside_path(wal, identity)
        if current.is_file() and not current.is_symlink() and not wal.exists():
            os.replace(current, wal)
    _discard_superseded_wals(wal)


def _discard_superseded_wals(wal: Path) -> None:
    prefix = f"{wal.name}."
    try:
        names = os.listdir(wal.parent)
    except OSError:
        return
    for name in names:
        if not (name.startswith(prefix) and name.endswith(_SET_ASIDE_SUFFIX)):
            continue
        if not _SET_ASIDE_IDENTITY.fullmatch(name[len(prefix) : -len(_SET_ASIDE_SUFFIX)]):
            continue
        candidate = wal.parent / name
        try:
            is_regular = stat.S_ISREG(candidate.lstat().st_mode)
        except OSError:
            continue
        if is_regular:
            _discard_set_aside_wal(candidate)


def _discard_set_aside_wal(set_aside: Path) -> None:
    try:
        set_aside.unlink(missing_ok=True)
    except OSError as exc:
        logger.warning("Could not remove the superseded WAL %s, the next edit retries: %s", set_aside, exc)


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
            identity = _db_identity(db_file)
            if identity is None:
                wal.unlink(missing_ok=True)
            elif wal.exists():
                set_aside = _set_aside_path(wal, identity)
                os.replace(wal, set_aside)
    except BaseException:
        if set_aside is not None:
            try:
                if set_aside.exists():
                    _restore_wal(set_aside, wal, db_file)
            except OSError as exc:
                logger.warning("Could not restore the WAL %s, the next edit retries: %s", set_aside, exc)
        raise
    if set_aside is not None:
        _discard_set_aside_wal(set_aside)
