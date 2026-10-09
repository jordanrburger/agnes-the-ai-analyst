from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Engine

from src.models.memory_items import MemoryItem, MemoryItemUsage

DELIVERED = "delivered"
RETRIEVED = "retrieved"
USAGE_KINDS = (DELIVERED, RETRIEVED)


class MemoryItemUsagePgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self._usage = MemoryItemUsage.__table__
        self._items = MemoryItem.__table__

    def record(
        self,
        *,
        source: str,
        thread_id: str,
        kind: str,
        refs: Sequence[tuple[str, int]],
        user_id: str | None = None,
    ) -> int:
        if kind not in USAGE_KINDS:
            raise ValueError(f"unknown_usage_kind:{kind}")
        wanted = list(dict.fromkeys((str(item_id), int(revision)) for item_id, revision in refs))
        if not wanted or not source or not thread_id:
            return 0
        with self._engine.begin() as conn:
            known = {
                row[0]
                for row in conn.execute(
                    sa.select(self._items.c.id).where(self._items.c.id.in_([item_id for item_id, _ in wanted]))
                )
            }
            rows = [
                {
                    "source": source,
                    "thread_id": thread_id,
                    "item_id": item_id,
                    "revision": revision,
                    "kind": kind,
                    "user_id": user_id,
                }
                for item_id, revision in wanted
                if item_id in known
            ]
            if not rows:
                return 0
            inserted = conn.execute(
                pg_insert(self._usage).values(rows).on_conflict_do_nothing().returning(self._usage.c.item_id)
            )
            return len(inserted.fetchall())

    def recent_use_counts(
        self,
        item_ids: Sequence[str],
        *,
        since: datetime,
        until: datetime | None = None,
        kinds: Sequence[str] = (RETRIEVED,),
    ) -> dict[str, int]:
        wanted = list(dict.fromkeys(item_ids))
        if not wanted or not kinds:
            return {}
        usage = self._usage
        conversations = sa.func.count(sa.distinct(sa.func.concat(usage.c.source, ":", usage.c.thread_id)))
        stmt = (
            sa.select(usage.c.item_id, conversations)
            .where(usage.c.item_id.in_(wanted), usage.c.first_seen_at >= since, usage.c.kind.in_(list(kinds)))
            .group_by(usage.c.item_id)
        )
        if until is not None:
            stmt = stmt.where(usage.c.first_seen_at <= until)
        with self._engine.connect() as conn:
            return {item_id: int(count) for item_id, count in conn.execute(stmt)}

    def list_for_thread(self, source: str, thread_id: str) -> list[dict]:
        usage = self._usage
        stmt = (
            sa.select(usage)
            .where(usage.c.source == source, usage.c.thread_id == thread_id)
            .order_by(usage.c.kind, usage.c.item_id, usage.c.revision)
        )
        with self._engine.connect() as conn:
            return [dict(row._mapping) for row in conn.execute(stmt)]
