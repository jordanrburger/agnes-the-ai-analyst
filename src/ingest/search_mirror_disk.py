from __future__ import annotations

import os
from dataclasses import dataclass

import sqlalchemy as sa
from sqlalchemy.engine import URL

from src import disk_guard
from src.search import collection_mirror

BYTES_PER_CHUNK_ESTIMATE = 14 * 1024
COMPOSE_HOST = "postgres"
LOW_DISK = "low_disk"
DISK_UNKNOWN = "disk_unknown"

_CHUNK_ESTIMATE = "SELECT reltuples FROM pg_class WHERE oid = 'corpus_chunks'::regclass"
_COPIED = "SELECT count(*) FROM search_documents WHERE kind = :kind"
COUNT_TIMEOUT = "5s"
QUERY_CANCELED = "57014"


@dataclass(frozen=True)
class Verdict:
    status: str
    reason: str
    free_bytes: int | None = None
    floor_bytes: int | None = None
    needed_bytes: int = 0


@dataclass(frozen=True)
class Disk:
    volume: str | None
    estimate_bytes: int

    def verdict(self, need_bytes: int) -> Verdict | None:
        if self.volume is None:
            return Verdict(DISK_UNKNOWN, "the free space of the Postgres server cannot be read: it is not on this host")
        reading = disk_guard.reading(self.volume)
        if reading is None:
            return Verdict(DISK_UNKNOWN, f"the free space of {self.volume} cannot be read")
        low = disk_guard.DiskBudget(reading.free_bytes, reading.floor_bytes, (), 0).admit(
            disk_guard.DiskNeed(output_bytes=need_bytes)
        )
        if low is None:
            return None
        return Verdict(LOW_DISK, low.reason, reading.free_bytes, reading.floor_bytes, need_bytes)


def volume_path(url: URL, data_directory: str | None, data_dir: str) -> str | None:
    if data_directory and os.path.isdir(data_directory):
        return data_directory
    if url.host == COMPOSE_HOST:
        return data_dir
    return None


def open_disk(engine: sa.Engine) -> Disk:
    from src.db import _get_data_dir

    with engine.connect() as conn:
        try:
            data_directory = conn.execute(sa.text("SHOW data_directory")).scalar()
        except sa.exc.DBAPIError:
            data_directory = None
        conn.rollback()
        chunks = conn.execute(sa.text(_CHUNK_ESTIMATE)).scalar()
        conn.rollback()
        conn.execute(sa.text(f"SET LOCAL statement_timeout = '{COUNT_TIMEOUT}'"))
        try:
            documents = conn.execute(sa.text(_COPIED), {"kind": collection_mirror.KIND}).scalar()
        except sa.exc.OperationalError as exc:
            if getattr(exc.orig, "sqlstate", None) != QUERY_CANCELED:
                raise
            documents = chunks
    to_copy = max((chunks or 0) - max(documents or 0, 0), 0)
    return Disk(volume_path(engine.url, data_directory, str(_get_data_dir())), int(to_copy * BYTES_PER_CHUNK_ESTIMATE))
