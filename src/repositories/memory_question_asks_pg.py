from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Any, cast
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Engine

from src.brain_testing.visibility import visible
from src.models.memory_signals import MemoryQuestionAsk

ASK_CHANNELS = ("inbox", "chat")
ASK_OUTCOMES = ("answered", "not_me", "dismissed", "expired", "escalated")
ASK_ROUTES = ("metric_owner", "teacher", "curator", "decision_owner", "admin")


class MemoryQuestionAsksPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self._table = cast(sa.Table, MemoryQuestionAsk.__table__)

    def record(
        self,
        *,
        question_id: str,
        question_key: str,
        subject: str,
        user_id: str,
        channel: str,
        chat_id: str | None = None,
        turn_id: str | None = None,
        match: str | None = None,
        routed_as: str | None = None,
    ) -> dict[str, Any] | None:
        if channel not in ASK_CHANNELS:
            raise ValueError(f"unknown_ask_channel:{channel}")
        if routed_as is not None and routed_as not in ASK_ROUTES:
            raise ValueError(f"unknown_ask_route:{routed_as}")
        stmt = (
            pg_insert(self._table)
            .values(
                id=uuid4().hex,
                question_id=question_id,
                question_key=question_key,
                subject=subject,
                user_id=user_id,
                channel=channel,
                chat_id=chat_id,
                turn_id=turn_id,
                match=match,
                routed_as=routed_as,
            )
            .on_conflict_do_nothing()
            .returning(*self._table.c)
        )
        with self._engine.begin() as conn:
            row = conn.execute(stmt).first()
        return dict(row._mapping) if row else None

    def get(self, ask_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(sa.select(self._table).where(self._table.c.id == ask_id, visible(self._table))).first()
        return dict(row._mapping) if row else None

    def for_chat(self, chat_id: str) -> dict[str, Any] | None:
        t = self._table
        with self._engine.connect() as conn:
            row = conn.execute(sa.select(t).where(t.c.chat_id == chat_id, t.c.channel == "chat", visible(t))).first()
        return dict(row._mapping) if row else None

    def settle(
        self, ask_id: str, *, user_id: str, outcome: str, answer_signal_id: str | None = None
    ) -> dict[str, Any] | None:
        if outcome not in ASK_OUTCOMES:
            raise ValueError(f"unknown_ask_outcome:{outcome}")
        t = self._table
        stmt = (
            sa.update(t)
            .where(t.c.id == ask_id, t.c.user_id == user_id, t.c.outcome.is_(None))
            .values(outcome=outcome, outcome_at=sa.func.now(), answer_signal_id=answer_signal_id)
            .returning(*t.c)
        )
        with self._engine.begin() as conn:
            row = conn.execute(stmt).first()
        return dict(row._mapping) if row else None

    def history(self, user_id: str) -> list[dict[str, Any]]:
        t = self._table
        stmt = sa.select(t.c.question_key, t.c.asked_at, t.c.outcome, t.c.channel).where(
            t.c.user_id == user_id, visible(t)
        )
        with self._engine.connect() as conn:
            return [dict(r._mapping) for r in conn.execute(stmt)]

    def topic_of(self, source: str, thread_id: str) -> str | None:
        stmt = sa.text(
            "SELECT topic_id FROM session_conversation_paths WHERE source = :s AND thread_id = :t AND topic_id IS NOT NULL"
        )
        with self._engine.connect() as conn:
            value = conn.execute(stmt, {"s": source, "t": thread_id}).scalar()
        return str(value) if value is not None else None

    def expire_before(self, cutoff: datetime, *, channel: str) -> list[dict[str, Any]]:
        t = self._table
        stmt = (
            sa.update(t)
            .where(t.c.channel == channel, t.c.outcome.is_(None), t.c.asked_at < cutoff)
            .values(outcome="expired", outcome_at=sa.func.now())
            .returning(*t.c)
        )
        with self._engine.begin() as conn:
            return [dict(r._mapping) for r in conn.execute(stmt)]

    def counts_since(self, since: datetime, *, channel: str) -> dict[str, int]:
        t = self._table
        state = sa.func.coalesce(t.c.outcome, sa.literal_column("'open'")).label("state")
        stmt = (
            sa.select(state, sa.func.count())
            .where(t.c.asked_at >= since, t.c.channel == channel, visible(t))
            .group_by(sa.literal_column("state"))
        )
        with self._engine.connect() as conn:
            found = {str(k): int(n) for k, n in conn.execute(stmt)}
        return {
            "asked": sum(found.values()),
            "answered": found.get("answered", 0),
            "not_me": found.get("not_me", 0),
            "dismissed": found.get("dismissed", 0),
            "expired": found.get("expired", 0),
            "open": found.get("open", 0),
        }

    @contextmanager
    def routing_lock(self, *, wait: bool = True) -> Iterator[bool]:
        key = {"key": "memory-question-routing"}
        with self._engine.connect() as conn:
            if wait:
                conn.execute(sa.text("SELECT pg_advisory_lock(hashtext(:key))"), key)
                held = True
            else:
                held = bool(conn.execute(sa.text("SELECT pg_try_advisory_lock(hashtext(:key))"), key).scalar())
            try:
                yield held
            finally:
                if held:
                    conn.execute(sa.text("SELECT pg_advisory_unlock(hashtext(:key))"), key)
                conn.commit()

    def settled_since(self, since: datetime, *, channel: str) -> dict[str, int]:
        t = self._table
        stmt = (
            sa.select(t.c.outcome, sa.func.count())
            .where(t.c.outcome_at >= since, t.c.channel == channel, t.c.outcome.is_not(None), visible(t))
            .group_by(t.c.outcome)
        )
        with self._engine.connect() as conn:
            found = {str(k): int(n) for k, n in conn.execute(stmt)}
        return {outcome: found.get(outcome, 0) for outcome in ASK_OUTCOMES}

    def open_question_keys(self, *, channel: str) -> list[str]:
        t = self._table
        stmt = sa.select(t.c.question_key).where(t.c.channel == channel, t.c.outcome.is_(None), visible(t)).distinct()
        with self._engine.connect() as conn:
            return [str(k) for k in conn.execute(stmt).scalars()]

    def open_for_keys(self, keys: list[str], *, channel: str) -> list[dict[str, Any]]:
        if not keys:
            return []
        t = self._table
        stmt = sa.select(t).where(t.c.channel == channel, t.c.outcome.is_(None), t.c.question_key.in_(keys), visible(t))
        with self._engine.connect() as conn:
            return [dict(r._mapping) for r in conn.execute(stmt)]

    def open_for_user(self, user_id: str, *, channel: str) -> list[dict[str, Any]]:
        t = self._table
        stmt = (
            sa.select(t)
            .where(t.c.user_id == user_id, t.c.channel == channel, t.c.outcome.is_(None), visible(t))
            .order_by(t.c.asked_at.desc(), t.c.id)
        )
        with self._engine.connect() as conn:
            return [dict(r._mapping) for r in conn.execute(stmt)]

    def curator_passes(self, *, channel: str) -> dict[str, set[str]]:
        t = self._table
        stmt = sa.select(t.c.question_key, t.c.user_id).where(
            t.c.channel == channel, t.c.outcome == "not_me", t.c.routed_as == "curator", visible(t)
        )
        found: dict[str, set[str]] = {}
        with self._engine.connect() as conn:
            for key, user_id in conn.execute(stmt):
                found.setdefault(str(key), set()).add(str(user_id))
        return found
