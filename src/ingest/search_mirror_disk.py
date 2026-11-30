from __future__ import annotations

import os
from dataclasses import dataclass

import sqlalchemy as sa
from sqlalchemy.engine import URL

from src import disk_guard

BYTES_PER_CHUNK_ESTIMATE = 14 * 1024
LOCAL_HOSTS = frozenset({"", "localhost", "127.0.0.1", "::1", "postgres"})
LOW_DISK = "low_disk"
DISK_UNKNOWN = "disk_unknown"

_MIRROR_STATS = (
    "SELECT (SELECT reltuples FROM pg_class WHERE oid = 'corpus_chunks'::regclass), "
    "(SELECT reltuples FROM pg_class WHERE oid = 'search_documents'::regclass)"
)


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
    host = url.host or str(url.query.get("host", ""))
    if host.startswith("/") or host in LOCAL_HOSTS:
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
        chunks, documents = conn.execute(sa.text(_MIRROR_STATS)).one()
    to_copy = max((chunks or 0) - max(documents or 0, 0), 0)
    return Disk(volume_path(engine.url, data_directory, str(_get_data_dir())), int(to_copy * BYTES_PER_CHUNK_ESTIMATE))
