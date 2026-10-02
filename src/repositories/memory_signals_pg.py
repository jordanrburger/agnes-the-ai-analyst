from __future__ import annotations

import json
import secrets
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.models.memory_signals import MemorySignal

_JSON_FIELDS = ("evidence_turn_ids", "entities", "pii_findings")


def _decode(row: dict[str, Any]) -> dict[str, Any]:
    out = dict(row)
    for key in _JSON_FIELDS:
        value = out.get(key)
        if isinstance(value, str):
            try:
                out[key] = json.loads(value)
            except (TypeError, ValueError):
                out[key] = []
        elif value is None:
            out[key] = []
    return out


class MemorySignalsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self._table = MemorySignal.__table__

    def replace_for_conversation(
        self,
        *,
        source: str,
        thread_id: str,
        conversation_end: datetime | None,
        prompt_version: int,
        rows: list[dict[str, Any]],
    ) -> bool:
        table = self._table
        same_conversation = sa.and_(
            table.c.source == source,
            table.c.thread_id == thread_id,
            table.c.prompt_version == prompt_version,
        )
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("SELECT pg_advisory_xact_lock(hashtext(:key))"),
                {"key": f"memory_signals:{source}:{thread_id}"},
            )
            stored_end = conn.execute(
                sa.select(sa.func.max(table.c.conversation_end)).where(same_conversation)
            ).scalar()
            if stored_end is not None and (conversation_end is None or conversation_end < stored_end):
                return False
            conn.execute(sa.delete(table).where(same_conversation))
            for row in rows:
                conn.execute(
                    sa.insert(table).values(
                        id="msig_" + secrets.token_hex(8),
                        source=source,
                        thread_id=thread_id,
                        prompt_version=prompt_version,
                        conversation_end=conversation_end,
                        **row,
                    )
                )
        return True

    def list_signals(self, *, limit: int = 50, kind: str | None = None) -> list[dict[str, Any]]:
        table = self._table
        stmt = sa.select(table).order_by(table.c.created_at.desc(), table.c.id).limit(limit)
        if kind is not None:
            stmt = stmt.where(table.c.signal_kind == kind)
        with self._engine.connect() as conn:
            return [_decode(dict(r._mapping)) for r in conn.execute(stmt)]

    def counts_by_kind(self) -> dict[str, int]:
        table = self._table
        stmt = sa.select(table.c.signal_kind, sa.func.count()).group_by(table.c.signal_kind)
        with self._engine.connect() as conn:
            return {kind: int(count) for kind, count in conn.execute(stmt)}
