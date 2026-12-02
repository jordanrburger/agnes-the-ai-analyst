from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.models.session_analysis_snapshots import SessionAnalysisSnapshot

_TABLE = SessionAnalysisSnapshot.__table__
_SUMMARY_COLUMNS = (_TABLE.c.id, _TABLE.c.label, _TABLE.c.taken_at, _TABLE.c.as_of, _TABLE.c.since, _TABLE.c.backdated)


class SessionAnalysisSnapshotsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    def create(
        self,
        *,
        label: str | None,
        taken_at: datetime,
        as_of: datetime,
        since: datetime | None,
        backdated: bool,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        row = {
            "id": uuid.uuid4().hex,
            "label": label,
            "taken_at": taken_at,
            "as_of": as_of,
            "since": since,
            "backdated": backdated,
            "payload": payload,
        }
        with self._engine.begin() as conn:
            conn.execute(sa.insert(_TABLE).values(**row))
        return row

    def list(self, *, limit: int = 200, offset: int = 0) -> list[dict[str, Any]]:
        stmt = (
            sa.select(*_SUMMARY_COLUMNS)
            .order_by(_TABLE.c.as_of.desc(), _TABLE.c.taken_at.desc(), _TABLE.c.id)
            .limit(limit)
            .offset(offset)
        )
        with self._engine.connect() as conn:
            return [dict(r) for r in conn.execute(stmt).mappings()]

    def get(self, snapshot_id: str) -> dict[str, Any] | None:
        stmt = sa.select(*_SUMMARY_COLUMNS, _TABLE.c.payload).where(_TABLE.c.id == snapshot_id)
        with self._engine.connect() as conn:
            row = conn.execute(stmt).mappings().first()
        return dict(row) if row else None
