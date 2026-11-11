from __future__ import annotations

from datetime import datetime, timedelta

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

FUTURE_TOLERANCE = timedelta(seconds=60)


class StaleReadTime(Exception):
    def __init__(self, read_at: datetime, last_read_at: datetime):
        self.read_at = read_at
        self.last_read_at = last_read_at
        super().__init__(
            f"read time {read_at.isoformat()} is older than this writer's last write ({last_read_at.isoformat()})"
        )


class ReadTimeInFuture(Exception):
    def __init__(self, read_at: datetime, now: datetime):
        self.read_at = read_at
        self.now = now
        super().__init__(f"read time {read_at.isoformat()} is in the future (server time {now.isoformat()})")


class SyncWriterWatermarksPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def claim_read_time(self, conn: Connection, owner_id: str, read_at: datetime) -> None:
        if read_at.tzinfo is None:
            raise ValueError("read time must carry a time zone")
        now = conn.execute(sa.text("SELECT clock_timestamp()")).scalar_one()
        if read_at > now + FUTURE_TOLERANCE:
            raise ReadTimeInFuture(read_at, now)
        conn.execute(
            sa.text("INSERT INTO sync_writer_watermarks (owner_id) VALUES (:o) ON CONFLICT (owner_id) DO NOTHING"),
            {"o": owner_id},
        )
        last = conn.execute(
            sa.text("SELECT last_read_at FROM sync_writer_watermarks WHERE owner_id = :o FOR UPDATE"),
            {"o": owner_id},
        ).scalar_one()
        if last is not None and read_at < last:
            raise StaleReadTime(read_at, last)
        conn.execute(
            sa.text("UPDATE sync_writer_watermarks SET last_read_at = :r WHERE owner_id = :o"),
            {"o": owner_id, "r": read_at},
        )

    def get(self, owner_id: str) -> datetime | None:
        with self._engine.connect() as conn:
            return conn.execute(
                sa.text("SELECT last_read_at FROM sync_writer_watermarks WHERE owner_id = :o"),
                {"o": owner_id},
            ).scalar()
