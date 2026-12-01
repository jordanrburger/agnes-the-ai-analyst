from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Connection, Engine

from src.models.memory_signals import MemorySignalPlacement
from src.repositories.session_taxonomy_pg import not_private_sql

PLACES = ("definition", "brief", "question", "drop", "data_request")
SUBJECT_KINDS = ("existing_table", "new_table", "access")


class MemorySignalPlacementsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self._t = MemorySignalPlacement.__table__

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
            .returning(self._t.c.signal_id)
        )
        if conn is not None:
            return conn.execute(stmt).first() is not None
        with self._engine.begin() as own:
            return own.execute(stmt).first() is not None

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
        stmt = sa.text(
            "SELECT p.signal_id, p.place, p.subject_kind, p.subject AS placement_subject, p.scope, p.states_rule, "
            "p.reason, p.proposal_id, p.topic_id, p.settled_at, p.placed_at, "
            "ms.subject, ms.statement, ms.user_id, ms.source, ms.thread_id "
            "FROM memory_signal_placements p JOIN memory_signals ms ON ms.id = p.signal_id "
            "WHERE p.place = 'definition' AND p.settled_at IS NULL "
            "AND ms.withdrawn_at IS NULL AND ms.owner_user_id IS NULL "
            "AND ms.origin NOT IN ('personal_capture', 'personal_decline', 'agent_capture', 'agent_decline') "
            f"AND {not_private_sql('ms')} "
            "ORDER BY p.placed_at, p.signal_id"
        )
        with self._engine.connect() as conn:
            return [dict(row) for row in conn.execute(stmt).mappings()]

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
