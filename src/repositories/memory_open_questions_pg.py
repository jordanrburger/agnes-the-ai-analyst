from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Engine

from src.models.memory_signals import MemoryOpenQuestion

QUESTION_ANSWERED = "answered"
QUESTION_DISMISSED = "dismissed"
QUESTION_DECISIONS = (QUESTION_ANSWERED, QUESTION_DISMISSED)


class MemoryOpenQuestionsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self._table = MemoryOpenQuestion.__table__

    def by_keys(self, keys: Sequence[str]) -> dict[str, dict[str, Any]]:
        wanted = list(dict.fromkeys(keys))
        if not wanted:
            return {}
        stmt = sa.select(self._table).where(self._table.c.question_key.in_(wanted))
        with self._engine.connect() as conn:
            return {row.question_key: dict(row._mapping) for row in conn.execute(stmt)}

    def get_by_id(self, question_id: str) -> dict[str, Any] | None:
        stmt = sa.select(self._table).where(self._table.c.question_id == question_id)
        with self._engine.connect() as conn:
            row = conn.execute(stmt).first()
        return dict(row._mapping) if row is not None else None

    def decide(
        self,
        *,
        question_key: str,
        question_id: str,
        status: str,
        decided_by: str | None,
        note: str | None,
        answer_signal_id: str | None,
        considered_threads: Sequence[str],
    ) -> dict[str, Any]:
        if status not in QUESTION_DECISIONS:
            raise ValueError(f"unknown_question_status:{status}")
        values = {
            "question_id": question_id,
            "status": status,
            "decided_by": decided_by,
            "decided_at": sa.func.now(),
            "note": note,
            "answer_signal_id": answer_signal_id,
            "considered_threads": sorted(set(considered_threads)),
        }
        stmt = (
            pg_insert(self._table)
            .values(question_key=question_key, **values)
            .on_conflict_do_update(index_elements=[self._table.c.question_key], set_=values)
            .returning(*self._table.c)
        )
        with self._engine.begin() as conn:
            return dict(conn.execute(stmt).one()._mapping)

    def delete(self, question_key: str) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(sa.delete(self._table).where(self._table.c.question_key == question_key))
            return result.rowcount == 1
