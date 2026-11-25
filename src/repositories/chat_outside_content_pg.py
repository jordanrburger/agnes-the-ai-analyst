from __future__ import annotations

import re
import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Engine

from src.models.chat import ChatMessage, ChatSession
from src.models.chat_admin_changes import ChatOutsideContent, ChatOutsideValue

_MARKS = ChatOutsideContent.__table__
_VALUES = ChatOutsideValue.__table__
_MESSAGES = ChatMessage.__table__
_SESSIONS = ChatSession.__table__

VALUE_CAP = 20_000
CAP_SENTINEL = b"\x00" * 8
OBSERVED_SENTINEL = b"\x00" * 7 + b"\x01"
PERSON_WROTE_LIMIT = 50


def _boundary_pattern(value: str) -> str:
    escaped = re.sub(r"([\x00-\x2f\x3a-\x40\x5b-\x60\x7b-\x7f])", r"\\\1", value)
    edge = "[^a-z0-9_.:/-]"
    return f"(^|{edge}){escaped}[.:/]*($|{edge})"


class ChatOutsideContentPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    def mark(self, *, session_id: str, source_kind: str, source_label: str, turn_id: str | None, now: datetime) -> bool:
        stmt = pg_insert(_MARKS).values(
            id=uuid.uuid4().hex,
            session_id=session_id,
            source_kind=source_kind,
            source_label=source_label,
            turn_id=turn_id,
            first_seen_at=now,
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=["session_id", "source_kind", "source_label"],
            index_where=sa.text("cleared_at IS NULL"),
            set_={
                "first_seen_at": sa.func.greatest(_MARKS.c.first_seen_at, stmt.excluded.first_seen_at),
                "turn_id": stmt.excluded.turn_id,
            },
        ).returning(sa.literal_column("(xmax = 0)").label("inserted"))
        with self._engine.begin() as conn:
            row = conn.execute(stmt).first()
        return bool(row and row.inserted)

    def uncleared(self, session_id: str) -> list[dict[str, Any]]:
        stmt = (
            sa.select(*_MARKS.c)
            .where(_MARKS.c.session_id == session_id, _MARKS.c.cleared_at.is_(None))
            .order_by(_MARKS.c.first_seen_at, _MARKS.c.id)
        )
        with self._engine.connect() as conn:
            return [dict(r) for r in conn.execute(stmt).mappings()]

    def is_tainted(self, session_id: str) -> bool:
        stmt = sa.select(sa.literal(1)).where(_MARKS.c.session_id == session_id, _MARKS.c.cleared_at.is_(None)).limit(1)
        with self._engine.connect() as conn:
            return conn.execute(stmt).first() is not None

    def clear(self, session_id: str, *, by_user_id: str, now: datetime, seen_up_to: datetime | None = None) -> int:
        stmt = (
            sa.update(_MARKS)
            .where(_MARKS.c.session_id == session_id, _MARKS.c.cleared_at.is_(None))
            .values(cleared_at=now, cleared_by_user_id=by_user_id)
        )
        if seen_up_to is not None:
            stmt = stmt.where(_MARKS.c.first_seen_at <= seen_up_to)
        with self._engine.begin() as conn:
            return conn.execute(stmt).rowcount

    def reset(self, session_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(sa.delete(_MARKS).where(_MARKS.c.session_id == session_id))
            conn.execute(sa.delete(_VALUES).where(_VALUES.c.session_id == session_id))

    def purge_orphans(self, batch: int = 1000) -> int:
        total = 0
        for table in ("chat_outside_content", "chat_outside_values"):
            stmt = sa.text(
                f"DELETE FROM {table} WHERE ctid IN ("
                f"SELECT t.ctid FROM {table} t WHERE NOT EXISTS "
                "(SELECT 1 FROM chat_sessions s WHERE s.id = t.session_id) LIMIT :n)"
            )
            while True:
                with self._engine.begin() as conn:
                    deleted = conn.execute(stmt, {"n": batch}).rowcount
                total += deleted
                if deleted < batch:
                    break
        return total

    def add_values(self, session_id: str, rows: list[tuple[bytes, str, str, str]], now: datetime) -> None:
        if not rows:
            return
        with self._engine.begin() as conn:
            conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"outside_values:{session_id}"})
            held = int(
                conn.execute(
                    sa.select(sa.func.count())
                    .select_from(_VALUES)
                    .where(
                        _VALUES.c.session_id == session_id,
                        _VALUES.c.value_hash.not_in([CAP_SENTINEL, OBSERVED_SENTINEL]),
                    )
                ).scalar_one()
            )
            room = max(VALUE_CAP - held, 0)
            accepted = rows[:room]
            capped = len(rows) > room
            payload = [
                {
                    "session_id": session_id,
                    "value_hash": value_hash,
                    "kind": kind,
                    "source_kind": source_kind,
                    "source_label": source_label,
                    "first_seen_at": now,
                }
                for value_hash, kind, source_kind, source_label in accepted
            ]
            if capped:
                payload.append(
                    {
                        "session_id": session_id,
                        "value_hash": CAP_SENTINEL,
                        "kind": "cap",
                        "source_kind": "cap",
                        "source_label": "cap",
                        "first_seen_at": now,
                    }
                )
            if payload:
                conn.execute(
                    pg_insert(_VALUES)
                    .values(payload)
                    .on_conflict_do_nothing(index_elements=["session_id", "value_hash"])
                )

    def is_observed(self, session_id: str) -> bool:
        stmt = (
            sa.select(sa.literal(1))
            .where(_VALUES.c.session_id == session_id, _VALUES.c.value_hash == OBSERVED_SENTINEL)
            .limit(1)
        )
        with self._engine.connect() as conn:
            return conn.execute(stmt).first() is not None

    def mark_observed(self, session_id: str, now: datetime) -> None:
        stmt = (
            pg_insert(_VALUES)
            .values(
                session_id=session_id,
                value_hash=OBSERVED_SENTINEL,
                kind="observed",
                source_kind="observed",
                source_label="observed",
                first_seen_at=now,
            )
            .on_conflict_do_nothing(index_elements=["session_id", "value_hash"])
        )
        with self._engine.begin() as conn:
            conn.execute(stmt)

    def value_hits(self, session_id: str, hashes: list[bytes]) -> dict[bytes, dict[str, Any]]:
        if not hashes:
            return {}
        with self._engine.connect() as conn:
            sentinel = (
                conn.execute(
                    sa.select(*_VALUES.c).where(
                        _VALUES.c.session_id == session_id, _VALUES.c.value_hash == CAP_SENTINEL
                    )
                )
                .mappings()
                .first()
            )
            if sentinel is not None:
                return {h: dict(sentinel) for h in hashes}
            rows = conn.execute(
                sa.select(*_VALUES.c).where(_VALUES.c.session_id == session_id, _VALUES.c.value_hash.in_(hashes))
            ).mappings()
            return {bytes(r["value_hash"]): dict(r) for r in rows}

    def person_wrote(self, session_id: str, values: list[str]) -> set[str]:
        candidates = [v.lower() for v in values[:PERSON_WROTE_LIMIT] if v]
        if not candidates:
            return set()
        patterns = [_boundary_pattern(v) for v in candidates]
        stmt = sa.text(
            "SELECT t.v FROM unnest(:vals, :pats) AS t(v, p) WHERE EXISTS ("
            "SELECT 1 FROM chat_messages m WHERE m.session_id = :sid AND m.role = 'user' "
            "AND lower(m.sender_email) = (SELECT lower(s.user_email) FROM chat_sessions s WHERE s.id = m.session_id) "
            "AND lower(m.content) ~ t.p)"
        ).bindparams(
            sa.bindparam("vals", candidates, type_=ARRAY(sa.Text)),
            sa.bindparam("pats", patterns, type_=ARRAY(sa.Text)),
            sa.bindparam("sid", session_id),
        )
        with self._engine.connect() as conn:
            return {r[0] for r in conn.execute(stmt)}
