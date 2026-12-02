from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, cast

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import Engine

from src.brain_testing.tagged_tables import TAGGED_TABLES
from src.models.brain_testing import BrainTestData

RETENTION = timedelta(days=7)


class BrainTestDataPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self._data = cast(sa.Table, BrainTestData.__table__)

    def record(self, run_id: str, *, now: datetime) -> dict[str, Any]:
        with self._engine.begin() as conn:
            conn.execute(
                insert(self._data)
                .values(run_id=run_id, created_at=now, expires_at=now + RETENTION)
                .on_conflict_do_nothing(index_elements=["run_id"])
            )
        return self.get(run_id) or {}

    def get(self, run_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(sa.select(self._data).where(self._data.c.run_id == run_id)).mappings().first()
        return dict(row) if row else None

    def expired(self, *, now: datetime, limit: int = 50) -> list[str]:
        with self._engine.connect() as conn:
            return list(
                conn.execute(
                    sa.select(self._data.c.run_id)
                    .where(self._data.c.deleted_at.is_(None), self._data.c.expires_at < now)
                    .order_by(self._data.c.expires_at, self._data.c.run_id)
                    .limit(limit)
                ).scalars()
            )

    def delete_data(self, run_id: str, *, deleted_by: str, now: datetime) -> dict[str, int]:
        removed: dict[str, int] = {}
        with self._engine.begin() as conn:
            for table in TAGGED_TABLES:
                result = conn.execute(sa.text(f"DELETE FROM {table} WHERE test_run_id = :run"), {"run": run_id})
                if result.rowcount:
                    removed[table] = int(result.rowcount)
            conn.execute(
                sa.update(self._data)
                .where(self._data.c.run_id == run_id)
                .values(deleted_at=now, deleted_by=deleted_by)
            )
        return removed

    def tagged_row_counts(self, run_id: str) -> dict[str, int]:
        counts: dict[str, int] = {}
        with self._engine.connect() as conn:
            for table in TAGGED_TABLES:
                count = conn.execute(
                    sa.text(f"SELECT count(*) FROM {table} t WHERE t.test_run_id = :run"), {"run": run_id}
                ).scalar_one()
                if count:
                    counts[table] = int(count)
        return counts
