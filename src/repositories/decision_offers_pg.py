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
from src.models.company_decisions import DecisionOffer, DecisionRequest

OFFER_KINDS = ("two_answers", "rule_vs_definition", "not_confirmed")
OFFER_SURFACES = ("web", "claude_code", "link")
OFFER_OUTCOMES = ("settled", "answered", "disagreed", "not_sure", "asked", "not_me", "stopped", "closed")
CONVERSATION_SURFACES = ("web", "claude_code")


class DecisionOffersPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self._table = cast(sa.Table, DecisionOffer.__table__)

    def record(
        self,
        *,
        item_key: str,
        item_kind: str,
        subject: str,
        user_id: str,
        surface: str,
        chat_id: str | None = None,
        turn_id: str | None = None,
        match: str | None = None,
        asked_by: str | None = None,
        note: str | None = None,
    ) -> dict[str, Any] | None:
        if item_kind not in OFFER_KINDS:
            raise ValueError(f"unknown_offer_kind:{item_kind}")
        if surface not in OFFER_SURFACES:
            raise ValueError(f"unknown_offer_surface:{surface}")
        stmt = (
            pg_insert(self._table)
            .values(
                id=f"do_{uuid4().hex[:16]}",
                item_key=item_key,
                item_kind=item_kind,
                subject=subject,
                user_id=user_id,
                surface=surface,
                chat_id=chat_id,
                turn_id=turn_id,
                match=match,
                asked_by=asked_by,
                note=note,
            )
            .on_conflict_do_nothing()
            .returning(*self._table.c)
        )
        with self._engine.begin() as conn:
            row = conn.execute(stmt).first()
        return dict(row._mapping) if row is not None else None

    def get(self, offer_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(sa.select(self._table).where(self._table.c.id == offer_id, visible(self._table))).first()
        return dict(row._mapping) if row is not None else None

    def for_conversation(self, surface: str, chat_id: str) -> dict[str, Any] | None:
        t = self._table
        with self._engine.connect() as conn:
            row = conn.execute(sa.select(t).where(t.c.surface == surface, t.c.chat_id == chat_id, visible(t))).first()
        return dict(row._mapping) if row is not None else None

    def open_for_user_item(self, user_id: str, item_key: str) -> dict[str, Any] | None:
        t = self._table
        stmt = (
            sa.select(t)
            .where(t.c.user_id == user_id, t.c.item_key == item_key, t.c.outcome.is_(None), visible(t))
            .order_by(t.c.offered_at.desc())
            .limit(1)
        )
        with self._engine.connect() as conn:
            row = conn.execute(stmt).first()
        return dict(row._mapping) if row is not None else None

    @contextmanager
    def item_lock(self, item_key: str) -> Iterator[bool]:
        key = {"k": f"decision_offer:{item_key}"}
        with self._engine.connect() as conn:
            got = bool(conn.execute(sa.text("SELECT pg_try_advisory_lock(hashtextextended(:k, 0))"), key).scalar())
            conn.commit()
            try:
                yield got
            finally:
                if got:
                    conn.execute(sa.text("SELECT pg_advisory_unlock(hashtextextended(:k, 0))"), key)
                    conn.commit()

    def answers_for(self, result_ref: str, item_key: str) -> list[dict[str, Any]]:
        t = self._table
        stmt = (
            sa.select(t.c.user_id, t.c.reading)
            .where(t.c.result_ref == result_ref, t.c.item_key == item_key, t.c.outcome == "answered", visible(t))
            .order_by(t.c.outcome_at)
        )
        with self._engine.connect() as conn:
            return [dict(r._mapping) for r in conn.execute(stmt)]

    def answered_for_item(self, item_key: str) -> list[dict[str, Any]]:
        t = self._table
        stmt = (
            sa.select(t.c.user_id, t.c.reading)
            .where(t.c.item_key == item_key, t.c.outcome == "answered", visible(t))
            .order_by(t.c.outcome_at)
        )
        with self._engine.connect() as conn:
            return [dict(r._mapping) for r in conn.execute(stmt)]

    def open_asks(self, user_id: str) -> list[dict[str, Any]]:
        t = self._table
        stmt = (
            sa.select(t)
            .where(t.c.user_id == user_id, t.c.asked_by.is_not(None), t.c.outcome.is_(None), visible(t))
            .order_by(t.c.offered_at)
        )
        with self._engine.connect() as conn:
            return [dict(r._mapping) for r in conn.execute(stmt)]

    def open_in_conversations(self, user_id: str) -> list[dict[str, Any]]:
        t = self._table
        stmt = (
            sa.select(t)
            .where(t.c.user_id == user_id, t.c.surface.in_(CONVERSATION_SURFACES), t.c.outcome.is_(None), visible(t))
            .order_by(t.c.offered_at)
        )
        with self._engine.connect() as conn:
            return [dict(r._mapping) for r in conn.execute(stmt)]

    def move_to_conversation(
        self,
        offer_id: str,
        *,
        user_id: str,
        surface: str,
        chat_id: str,
        turn_id: str | None,
        match: str | None = "asked",
    ) -> dict[str, Any] | None:
        if surface not in OFFER_SURFACES:
            raise ValueError(f"unknown_offer_surface:{surface}")
        t = self._table
        taken = sa.exists().where(t.c.surface == surface, t.c.chat_id == chat_id, visible(t))
        stmt = (
            sa.update(t)
            .where(t.c.id == offer_id, t.c.user_id == user_id, t.c.outcome.is_(None), ~taken)
            .values(surface=surface, chat_id=chat_id, turn_id=turn_id, match=match)
            .returning(*t.c)
        )
        with self._engine.begin() as conn:
            row = conn.execute(stmt).first()
        return dict(row._mapping) if row is not None else None

    def history(self, user_id: str) -> list[dict[str, Any]]:
        t = self._table
        stmt = sa.select(t.c.item_key, t.c.surface, t.c.offered_at, t.c.outcome, t.c.asked_by).where(
            t.c.user_id == user_id, visible(t)
        )
        with self._engine.connect() as conn:
            return [dict(r._mapping) for r in conn.execute(stmt)]

    def item_outcomes(self, item_key: str) -> list[dict[str, Any]]:
        t = self._table
        stmt = (
            sa.select(t)
            .where(t.c.item_key == item_key, t.c.outcome.in_(["settled", "disagreed"]), visible(t))
            .order_by(t.c.outcome_at)
        )
        with self._engine.connect() as conn:
            return [dict(r._mapping) for r in conn.execute(stmt)]

    def settle(
        self,
        offer_id: str,
        *,
        user_id: str,
        outcome: str,
        reading: str | None = None,
        result_ref: str | None = None,
    ) -> dict[str, Any] | None:
        if outcome not in OFFER_OUTCOMES:
            raise ValueError(f"unknown_offer_outcome:{outcome}")
        t = self._table
        stmt = (
            sa.update(t)
            .where(t.c.id == offer_id, t.c.user_id == user_id, t.c.outcome.is_(None))
            .values(outcome=outcome, outcome_at=sa.func.now(), reading=reading, result_ref=result_ref)
            .returning(*t.c)
        )
        with self._engine.begin() as conn:
            row = conn.execute(stmt).first()
        return dict(row._mapping) if row is not None else None

    def settled_keys(self) -> set[str]:
        t = self._table
        requests = cast(sa.Table, DecisionRequest.__table__)
        decided = sa.select(requests.c.id).where(requests.c.status == "decided", visible(requests))
        stmt = (
            sa.select(t.c.item_key)
            .where(
                visible(t),
                sa.or_(
                    t.c.outcome == "settled",
                    sa.and_(t.c.outcome == "answered", t.c.result_ref.in_(decided)),
                ),
            )
            .distinct()
        )
        with self._engine.connect() as conn:
            return {str(r[0]) for r in conn.execute(stmt)}

    def counts_since(self, since: datetime) -> dict[str, int]:
        t = self._table
        outcome = sa.func.coalesce(t.c.outcome, sa.literal_column("'open'")).label("outcome")
        stmt = (
            sa.select(outcome, sa.func.count())
            .where(t.c.offered_at >= since, visible(t))
            .group_by(sa.literal_column("1"))
        )
        with self._engine.connect() as conn:
            found = {str(k): int(v) for k, v in conn.execute(stmt)}
        counts = {key: found.get(key, 0) for key in (*OFFER_OUTCOMES, "open")}
        counts["shown"] = sum(found.values())
        return counts

    def median_hours_to_settle(self, since: datetime) -> float | None:
        t = self._table
        first = (
            sa.select(t.c.item_key, sa.func.min(t.c.offered_at).label("first_at"))
            .where(t.c.offered_at >= since, visible(t))
            .group_by(t.c.item_key)
            .subquery()
        )
        settled = (
            sa.select(t.c.item_key, sa.func.min(t.c.outcome_at).label("settled_at"))
            .where(t.c.outcome == "settled", visible(t))
            .group_by(t.c.item_key)
            .subquery()
        )
        hours = sa.func.extract("epoch", settled.c.settled_at - first.c.first_at) / 3600.0
        stmt = sa.select(sa.func.percentile_cont(0.5).within_group(hours)).select_from(
            first.join(settled, first.c.item_key == settled.c.item_key)
        )
        with self._engine.connect() as conn:
            value = conn.execute(stmt).scalar()
        return float(value) if value is not None else None
