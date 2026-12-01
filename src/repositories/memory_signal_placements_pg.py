from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Connection, Engine

from src.models.memory_signals import MemorySignal, MemorySignalPlacement

PLACES = ("definition", "brief", "question", "drop", "data_request")
SUBJECT_KINDS = ("existing_table", "new_table", "access")


class MemorySignalPlacementsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self._t = MemorySignalPlacement.__table__
        self._signals = MemorySignal.__table__

    def place(
        self,
        signal_id: str,
        *,
        place: str,
        subject_kind: str | None,
        subject: str | None,
        scope: str | None,
        states_rule: bool,
        reason: str,
        proposal_id: str | None = None,
        conn: Connection | None = None,
    ) -> bool:
        stmt = (
            pg_insert(self._t)
            .values(
                signal_id=signal_id,
                place=place,
                subject_kind=subject_kind,
                subject=subject,
                scope=scope,
                states_rule=states_rule,
                reason=reason,
                proposal_id=proposal_id,
            )
            .on_conflict_do_nothing(index_elements=["signal_id"])
        )
        if conn is not None:
            return conn.execute(stmt).rowcount > 0
        with self._engine.begin() as own:
            return own.execute(stmt).rowcount > 0

    def placed(self, signal_ids: Sequence[str]) -> dict[str, dict[str, Any]]:
        if not signal_ids:
            return {}
        stmt = sa.select(self._t).where(self._t.c.signal_id.in_(list(signal_ids)))
        with self._engine.connect() as conn:
            return {row["signal_id"]: dict(row) for row in conn.execute(stmt).mappings()}

    def set_proposal(self, signal_id: str, proposal_id: str, conn: Connection | None = None) -> None:
        stmt = sa.update(self._t).where(self._t.c.signal_id == signal_id).values(proposal_id=proposal_id)
        if conn is not None:
            conn.execute(stmt)
            return
        with self._engine.begin() as own:
            own.execute(stmt)

    def open_definitions(self) -> list[dict[str, Any]]:
        stmt = (
            sa.select(
                self._t,
                self._signals.c.subject.label("signal_subject"),
                self._signals.c.statement,
                self._signals.c.user_id,
                self._signals.c.source,
                self._signals.c.thread_id,
            )
            .select_from(self._t.join(self._signals, self._signals.c.id == self._t.c.signal_id))
            .where(self._t.c.place == "definition", self._t.c.settled_at.is_(None))
            .order_by(self._t.c.placed_at, self._t.c.signal_id)
        )
        with self._engine.connect() as conn:
            rows = []
            for row in conn.execute(stmt).mappings():
                item = dict(row)
                item["placement_subject"] = item["subject"]
                item["subject"] = item.pop("signal_subject")
                rows.append(item)
            return rows

    def set_topic(self, signal_ids: Sequence[str], topic_id: str | None) -> None:
        if not signal_ids:
            return
        stmt = sa.update(self._t).where(self._t.c.signal_id.in_(list(signal_ids))).values(topic_id=topic_id)
        with self._engine.begin() as conn:
            conn.execute(stmt)

    def settle(self, signal_ids: Sequence[str]) -> int:
        if not signal_ids:
            return 0
        stmt = (
            sa.update(self._t)
            .where(self._t.c.signal_id.in_(list(signal_ids)), self._t.c.settled_at.is_(None))
            .values(settled_at=sa.func.now())
        )
        with self._engine.begin() as conn:
            return conn.execute(stmt).rowcount
