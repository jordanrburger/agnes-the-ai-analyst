from __future__ import annotations

from src.agents_managed import assert_unmanaged

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

PAUSE_CANCELLER = "system:agent_paused"
_ACTIVE_RUNS = "status IN ('queued', 'running')"


def agent_lock_key(agent_id: str) -> str:
    return f"agent:{agent_id}"


def lock_agent_shared_on(conn: Any, agent_id: str) -> None:
    conn.execute(sa.text("SELECT pg_advisory_xact_lock_shared(hashtext(:k))"), {"k": agent_lock_key(agent_id)})


def lock_agent_exclusive_on(conn: Any, agent_id: str) -> None:
    conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": agent_lock_key(agent_id)})


def is_paused_on(conn: Any, agent_id: str) -> bool:
    return conn.execute(sa.text("SELECT 1 FROM agent_pauses WHERE agent_id = :a"), {"a": agent_id}).first() is not None


class AgentPausesPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @contextmanager
    def dispatch_guard(self, agent_id: str) -> Iterator[bool]:
        with self._engine.begin() as conn:
            lock_agent_shared_on(conn, agent_id)
            yield is_paused_on(conn, agent_id)

    def is_paused(self, agent_id: str) -> bool:
        with self._engine.connect() as conn:
            return is_paused_on(conn, agent_id)

    def get(self, agent_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text("SELECT agent_id, paused_at, paused_by_user_id FROM agent_pauses WHERE agent_id = :a"),
                    {"a": agent_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row is not None else None

    def pause(self, agent_id: str, by_user_id: str | None, *, now: datetime | None = None) -> dict[str, Any]:
        with self._engine.begin() as conn:
            return self.pause_on(conn, agent_id, by_user_id, now=now)

    def pause_on(
        self, conn: Any, agent_id: str, by_user_id: str | None, *, now: datetime | None = None
    ) -> dict[str, Any]:
        assert_unmanaged(agent_id)
        at = now or datetime.now(UTC)
        lock_agent_exclusive_on(conn, agent_id)
        inserted = conn.execute(
            sa.text(
                "INSERT INTO agent_pauses (agent_id, paused_at, paused_by_user_id) VALUES (:a, :now, :by) "
                "ON CONFLICT (agent_id) DO NOTHING RETURNING paused_at"
            ),
            {"a": agent_id, "now": at, "by": by_user_id},
        ).first()
        paused_at = inserted[0] if inserted is not None else self._paused_at(conn, agent_id)
        flagged = (
            conn.execute(
                sa.text(
                    "UPDATE agent_runs SET cancel_requested_by = :by, cancel_requested_at = :now "
                    f"WHERE agent_id = :a AND {_ACTIVE_RUNS} AND cancel_requested_at IS NULL "
                    "RETURNING id, session_id, turn_id, dispatched_at, trigger_kind"
                ),
                {"a": agent_id, "by": PAUSE_CANCELLER, "now": at},
            )
            .mappings()
            .all()
        )
        chat_turns = (
            conn.execute(
                sa.text(
                    "SELECT agent_id, session_id, turn_id FROM agent_runs "
                    f"WHERE agent_id = :a AND {_ACTIVE_RUNS} AND trigger_kind = 'chat' "
                    "AND session_id IS NOT NULL AND turn_id IS NOT NULL"
                ),
                {"a": agent_id},
            )
            .mappings()
            .all()
        )
        return {
            "created": inserted is not None,
            "paused_at": paused_at,
            "runs": [
                {k: v for k, v in r.items() if k != "trigger_kind"} for r in flagged if r["trigger_kind"] != "chat"
            ],
            "chat_turns": [dict(r) for r in chat_turns],
        }

    def flag_runs_of_paused_agents(self, *, now: datetime | None = None, limit: int = 50) -> int:
        at = now or datetime.now(UTC)
        with self._engine.connect() as conn:
            agent_ids = [
                r[0]
                for r in conn.execute(
                    sa.text(
                        "SELECT DISTINCT p.agent_id FROM agent_pauses p JOIN agent_runs r ON r.agent_id = p.agent_id "
                        f"WHERE r.{_ACTIVE_RUNS} AND r.trigger_kind <> 'chat' AND r.cancel_requested_at IS NULL "
                        "LIMIT :limit"
                    ),
                    {"limit": limit},
                )
            ]
        flagged = 0
        for agent_id in agent_ids:
            with self._engine.begin() as conn:
                lock_agent_exclusive_on(conn, agent_id)
                if not is_paused_on(conn, agent_id):
                    continue
                res = conn.execute(
                    sa.text(
                        "UPDATE agent_runs SET cancel_requested_by = :by, cancel_requested_at = :now "
                        f"WHERE agent_id = :a AND {_ACTIVE_RUNS} AND trigger_kind <> 'chat' "
                        "AND cancel_requested_at IS NULL"
                    ),
                    {"a": agent_id, "by": PAUSE_CANCELLER, "now": at},
                )
                flagged += int(res.rowcount or 0)
        return flagged

    def active_chat_turns_of_paused_agents(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT r.id AS run_id, r.agent_id, r.session_id, r.turn_id FROM agent_runs r "
                        "JOIN agent_pauses p ON p.agent_id = r.agent_id "
                        "LEFT JOIN chat_turns t ON t.chat_id = r.session_id AND t.turn_id = r.turn_id "
                        f"WHERE r.{_ACTIVE_RUNS} AND r.trigger_kind = 'chat' "
                        "AND r.session_id IS NOT NULL AND r.turn_id IS NOT NULL AND t.stop_requested_at IS NULL "
                        "LIMIT :limit"
                    ),
                    {"limit": limit},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def flag_run(self, run_id: str, *, now: datetime | None = None) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE agent_runs SET cancel_requested_by = :by, cancel_requested_at = :now "
                    "WHERE id = :id AND cancel_requested_at IS NULL"
                ),
                {"id": run_id, "by": PAUSE_CANCELLER, "now": now or datetime.now(UTC)},
            )

    def resume(self, agent_id: str) -> bool:
        assert_unmanaged(agent_id)
        from src.repositories.agent_questions_pg import shift_deadlines_on

        with self._engine.begin() as conn:
            lock_agent_exclusive_on(conn, agent_id)
            paused_at = self._paused_at(conn, agent_id)
            res = conn.execute(sa.text("DELETE FROM agent_pauses WHERE agent_id = :a"), {"a": agent_id})
            if paused_at is not None:
                shift_deadlines_on(conn, agent_id, paused_at=paused_at, now=datetime.now(UTC))
        return bool(res.rowcount)

    def delete_for_agent(self, agent_id: str) -> None:
        self.resume(agent_id)

    @staticmethod
    def _paused_at(conn: Any, agent_id: str) -> datetime | None:
        return conn.execute(sa.text("SELECT paused_at FROM agent_pauses WHERE agent_id = :a"), {"a": agent_id}).scalar()
