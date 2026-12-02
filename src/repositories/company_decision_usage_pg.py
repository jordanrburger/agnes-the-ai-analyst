from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Engine

from src.brain_testing.visibility import visible
from src.models.company_decisions import CompanyDecision, CompanyDecisionUsage

DELIVERED = "delivered"
RETRIEVED = "retrieved"
USAGE_KINDS = (DELIVERED, RETRIEVED)
SOURCE_CHAT = "chat"
SOURCE_ANALYST = "analyst"
SOURCE_API = "api"
_CHUNK = 500


class CompanyDecisionUsagePgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self._usage = CompanyDecisionUsage.__table__
        self._decisions = CompanyDecision.__table__

    def record(self, *, source: str, thread_id: str, decision_ids: Sequence[str], kind: str, user_id: str) -> int:
        if kind not in USAGE_KINDS:
            raise ValueError(f"unknown_usage_kind:{kind}")
        wanted = list(dict.fromkeys(str(decision_id) for decision_id in decision_ids))
        if not wanted or not source or not user_id:
            return 0
        usage = self._usage
        with self._engine.begin() as conn:
            known = {
                row[0]
                for row in conn.execute(
                    sa.select(self._decisions.c.id).where(self._decisions.c.id.in_(wanted), visible(self._decisions))
                )
            }
            rows = [
                {
                    "source": source,
                    "thread_id": thread_id,
                    "decision_id": decision_id,
                    "kind": kind,
                    "user_id": user_id,
                }
                for decision_id in wanted
                if decision_id in known
            ]
            if not rows:
                return 0
            stmt = pg_insert(usage).values(rows)
            stmt = stmt.on_conflict_do_update(
                index_elements=[usage.c.source, usage.c.thread_id, usage.c.decision_id, usage.c.kind, usage.c.user_id],
                set_={"last_seen_at": sa.func.now()},
            ).returning(usage.c.decision_id)
            return len(conn.execute(stmt).fetchall())

    def delete_threads(
        self, keys: Sequence[tuple[str, str]], *, user_id: str | None = None, user_ids: Sequence[str] | None = None
    ) -> int:
        wanted = [(source, thread_id) for source, thread_id in dict.fromkeys(keys) if source and thread_id]
        usage = self._usage
        deleted = 0
        with self._engine.begin() as conn:
            for start in range(0, len(wanted), _CHUNK):
                chunk = wanted[start : start + _CHUNK]
                stmt = sa.delete(usage).where(sa.tuple_(usage.c.source, usage.c.thread_id).in_(chunk))
                if user_id is not None:
                    stmt = stmt.where(usage.c.user_id == user_id)
                if user_ids is not None:
                    stmt = stmt.where(usage.c.user_id.in_(list(user_ids)))
                deleted += conn.execute(stmt).rowcount or 0
        return deleted

    def delete_for_user(self, user_id: str) -> int:
        if not user_id:
            return 0
        usage = self._usage
        with self._engine.begin() as conn:
            return conn.execute(sa.delete(usage).where(usage.c.user_id == user_id)).rowcount or 0

    def retrieved_counts(self, decision_ids: Sequence[str], *, since: datetime) -> dict[str, int]:
        wanted = list(dict.fromkeys(decision_ids))
        if not wanted:
            return {}
        usage = self._usage
        stmt = (
            sa.select(usage.c.decision_id, sa.func.count())
            .where(
                usage.c.decision_id.in_(wanted),
                usage.c.kind == RETRIEVED,
                usage.c.last_seen_at >= since,
                visible(usage),
            )
            .group_by(usage.c.decision_id)
        )
        with self._engine.connect() as conn:
            return {decision_id: int(count) for decision_id, count in conn.execute(stmt)}
