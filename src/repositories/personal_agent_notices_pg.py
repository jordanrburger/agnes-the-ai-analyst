from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from typing import Any
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine


def _expanding(sql: str, *names: str) -> Any:
    return sa.text(sql).bindparams(*(sa.bindparam(name, expanding=True) for name in names))


def _ids(values: Iterable[str]) -> list[str]:
    return sorted({str(value) for value in values})


class PersonalAgentNoticesPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def open_on(
        self,
        conn: Connection,
        *,
        user_id: str,
        event_id: str,
        kind: str,
        artifact_id: str,
        delay_seconds: int,
        mention_id: str | None = None,
        level: str | None = None,
        actor_user_id: str | None = None,
    ) -> bool:
        result = conn.execute(
            sa.text(
                "INSERT INTO personal_agent_notices "
                "(id, user_id, event_id, kind, artifact_id, mention_id, level, actor_user_id, due_at) "
                "VALUES (:id, :uid, :event, :kind, :artifact, :mention, :level, :actor, "
                "clock_timestamp() + make_interval(secs => :delay)) "
                "ON CONFLICT (user_id, event_id) DO NOTHING"
            ),
            {
                "id": f"pno_{uuid4().hex}",
                "uid": user_id,
                "event": event_id,
                "kind": kind,
                "artifact": artifact_id,
                "mention": mention_id,
                "level": level,
                "actor": actor_user_id,
                "delay": int(delay_seconds),
            },
        )
        return bool(result.rowcount)

    def exists_for_event(self, user_id: str, event_id: str) -> bool:
        with self._engine.connect() as conn:
            return (
                conn.execute(
                    sa.text("SELECT 1 FROM personal_agent_notices WHERE user_id = :uid AND event_id = :event"),
                    {"uid": user_id, "event": event_id},
                ).first()
                is not None
            )

    def exists_for_mention(self, user_id: str, mention_id: str) -> bool:
        with self._engine.connect() as conn:
            return (
                conn.execute(
                    sa.text(
                        "SELECT 1 FROM personal_agent_notices "
                        "WHERE user_id = :uid AND mention_id = :mention AND kind = 'mention'"
                    ),
                    {"uid": user_id, "mention": mention_id},
                ).first()
                is not None
            )

    def open_event_ids(self, user_id: str, event_ids: Iterable[str]) -> set[str]:
        wanted = _ids(event_ids)
        if not wanted:
            return set()
        with self._engine.connect() as conn:
            return {
                str(value)
                for value in conn.execute(
                    _expanding(
                        "SELECT event_id FROM personal_agent_notices "
                        "WHERE user_id = :uid AND state = 'open' AND event_id IN :events",
                        "events",
                    ),
                    {"uid": user_id, "events": wanted},
                ).scalars()
            }

    def lock_states_on(self, conn: Connection, user_id: str, event_ids: Iterable[str]) -> dict[str, str]:
        wanted = _ids(event_ids)
        if not wanted:
            return {}
        rows = conn.execute(
            _expanding(
                "SELECT event_id, state FROM personal_agent_notices "
                "WHERE user_id = :uid AND event_id IN :events ORDER BY event_id FOR UPDATE",
                "events",
            ),
            {"uid": user_id, "events": wanted},
        )
        return {str(event_id): str(state) for event_id, state in rows}

    def recipient_event_ids_on(self, conn: Connection, user_id: str, event_ids: Iterable[str]) -> set[str]:
        wanted = _ids(event_ids)
        if not wanted:
            return set()
        return {
            str(value)
            for value in conn.execute(
                _expanding(
                    "SELECT event_id FROM artifact_events "
                    "WHERE audience = 'recipient' AND target_user_id = :uid AND event_id IN :events",
                    "events",
                ),
                {"uid": user_id, "events": wanted},
            ).scalars()
        }

    def claim_events_on(self, conn: Connection, user_id: str, event_ids: Iterable[str], state: str) -> int:
        wanted = _ids(event_ids)
        if not wanted:
            return 0
        result = conn.execute(
            _expanding(
                "UPDATE personal_agent_notices SET state = :state, claimed_at = clock_timestamp() "
                "WHERE user_id = :uid AND state = 'open' AND event_id IN :events",
                "events",
            ),
            {"uid": user_id, "events": wanted, "state": state},
        )
        return int(result.rowcount or 0)

    def claim_on(self, conn: Connection, notice_id: str, state: str) -> bool:
        result = conn.execute(
            sa.text(
                "UPDATE personal_agent_notices SET state = :state, claimed_at = clock_timestamp() "
                "WHERE id = :id AND state = 'open'"
            ),
            {"id": notice_id, "state": state},
        )
        return bool(result.rowcount)

    def hasten_on(self, conn: Connection, user_id: str, positions: Iterable[int], now: datetime) -> int:
        wanted = sorted({int(position) for position in positions})
        if not wanted:
            return 0
        result = conn.execute(
            _expanding(
                "UPDATE personal_agent_notices n SET due_at = :now FROM artifact_events e "
                "WHERE e.event_id = n.event_id AND n.user_id = :uid AND n.state = 'open' "
                "AND n.due_at > :now AND e.position IN :positions",
                "positions",
            ),
            {"uid": user_id, "positions": wanted, "now": now},
        )
        return int(result.rowcount or 0)

    def due(self, now: datetime, limit: int) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT * FROM personal_agent_notices WHERE state = 'open' AND due_at <= :now "
                    "ORDER BY due_at, id LIMIT :n"
                ),
                {"now": now, "n": int(limit)},
            ).mappings()
            return [dict(row) for row in rows]
