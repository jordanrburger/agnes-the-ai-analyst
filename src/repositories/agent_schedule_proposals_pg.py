from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.repositories.agent_pauses_pg import is_paused_on, lock_agent_shared_on
from src.repositories.agent_schedules_pg import insert_within_cap_on

_COLUMNS = (
    "id, agent_id, owner_user_id, session_id, name, schedule, timezone, prompt, status, schedule_id, "
    "created_at, expires_at, decided_at"
)


class ProposalRefusal(Exception):
    def __init__(self, code: str, status: int = 409) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


def _decode(row: Any, now: datetime) -> dict[str, Any] | None:
    if row is None:
        return None
    out = dict(row)
    if out["status"] == "pending" and out["expires_at"] <= now:
        out["status"] = "expired"
    return out


def agent_owned_on(conn: Any, agent_id: str, owner_user_id: str) -> bool:
    row = (
        conn.execute(sa.text("SELECT owner_user_id, deleted_at FROM agents WHERE id = :a"), {"a": agent_id})
        .mappings()
        .first()
    )
    return row is not None and row["deleted_at"] is None and str(row["owner_user_id"]) == str(owner_user_id)


def agent_block_reason_on(conn: Any, agent_id: str, owner_user_id: str) -> str | None:
    row = (
        conn.execute(
            sa.text("SELECT owner_user_id, status, is_default, deleted_at FROM agents WHERE id = :a"),
            {"a": agent_id},
        )
        .mappings()
        .first()
    )
    if row is None or row["deleted_at"] is not None or str(row["owner_user_id"]) != str(owner_user_id):
        return "agent_not_found"
    if row["is_default"]:
        return "default_agent"
    if (row["status"] or "") == "draft":
        return "agent_is_draft"
    if is_paused_on(conn, agent_id):
        return "agent_paused"
    return None


class AgentScheduleProposalsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def agent_block_reason(self, agent_id: str, owner_user_id: str) -> str | None:
        with self._engine.connect() as conn:
            return agent_block_reason_on(conn, agent_id, owner_user_id)

    def create(
        self,
        *,
        id: str,
        agent_id: str,
        owner_user_id: str,
        session_id: str,
        name: str,
        schedule: str,
        timezone: str,
        prompt: str,
        expires_at: datetime,
        max_pending: int,
    ) -> dict[str, Any]:
        now = datetime.now(UTC)
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("SELECT pg_advisory_xact_lock(hashtext(:k))"),
                {"k": f"agent-schedule-proposals:{agent_id}:{owner_user_id}"},
            )
            pending = conn.execute(
                sa.text(
                    "SELECT COUNT(*) FROM agent_schedule_proposals "
                    "WHERE agent_id = :a AND owner_user_id = :o AND status = 'pending' AND expires_at > :now"
                ),
                {"a": agent_id, "o": owner_user_id, "now": now},
            ).scalar_one()
            if int(pending) >= max_pending:
                raise ProposalRefusal("too_many_pending_proposals", 429)
            conn.execute(
                sa.text(
                    """
                    INSERT INTO agent_schedule_proposals
                      (id, agent_id, owner_user_id, session_id, name, schedule, timezone, prompt,
                       status, created_at, expires_at)
                    VALUES
                      (:id, :agent_id, :owner_user_id, :session_id, :name, :schedule, :timezone, :prompt,
                       'pending', :now, :expires_at)
                    """
                ),
                {
                    "id": id,
                    "agent_id": agent_id,
                    "owner_user_id": owner_user_id,
                    "session_id": session_id,
                    "name": name,
                    "schedule": schedule,
                    "timezone": timezone,
                    "prompt": prompt,
                    "now": now,
                    "expires_at": expires_at,
                },
            )
            row = (
                conn.execute(sa.text(f"SELECT {_COLUMNS} FROM agent_schedule_proposals WHERE id = :id"), {"id": id})
                .mappings()
                .first()
            )
        decoded = _decode(row, now)
        assert decoded is not None
        return decoded

    def purge_for_user(self, user_id: str) -> int:
        if not user_id:
            return 0
        with self._engine.begin() as conn:
            return (
                conn.execute(
                    sa.text("DELETE FROM agent_schedule_proposals WHERE owner_user_id = :u"), {"u": user_id}
                ).rowcount
                or 0
            )

    def delete_for_agent(self, agent_id: str) -> int:
        with self._engine.begin() as conn:
            return (
                conn.execute(
                    sa.text("DELETE FROM agent_schedule_proposals WHERE agent_id = :a"), {"a": agent_id}
                ).rowcount
                or 0
            )

    def purge_for_sessions(self, session_ids: list[str]) -> int:
        if not session_ids:
            return 0
        with self._engine.begin() as conn:
            return (
                conn.execute(
                    sa.text("DELETE FROM agent_schedule_proposals WHERE session_id = ANY(:ids)"),
                    {"ids": list(session_ids)},
                ).rowcount
                or 0
            )

    def get(self, id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text(f"SELECT {_COLUMNS} FROM agent_schedule_proposals WHERE id = :id"), {"id": id})
                .mappings()
                .first()
            )
        return _decode(row, datetime.now(UTC))

    def _lock_owned(self, conn: Any, id: str, owner_user_id: str, now: datetime) -> dict[str, Any]:
        row = (
            conn.execute(
                sa.text(f"SELECT {_COLUMNS} FROM agent_schedule_proposals WHERE id = :id FOR UPDATE"), {"id": id}
            )
            .mappings()
            .first()
        )
        proposal = _decode(row, now)
        if proposal is None or str(proposal["owner_user_id"]) != str(owner_user_id):
            raise ProposalRefusal("proposal_not_found", 404)
        return proposal

    def _stamp(self, conn: Any, id: str, status: str, now: datetime, schedule_id: str | None = None) -> dict[str, Any]:
        conn.execute(
            sa.text(
                "UPDATE agent_schedule_proposals SET status = :status, schedule_id = :schedule_id, decided_at = :now "
                "WHERE id = :id"
            ),
            {"status": status, "schedule_id": schedule_id, "now": now, "id": id},
        )
        row = (
            conn.execute(sa.text(f"SELECT {_COLUMNS} FROM agent_schedule_proposals WHERE id = :id"), {"id": id})
            .mappings()
            .first()
        )
        decoded = _decode(row, now)
        assert decoded is not None
        return decoded

    def decline(self, id: str, owner_user_id: str) -> dict[str, Any]:
        now = datetime.now(UTC)
        with self._engine.begin() as conn:
            proposal = self._lock_owned(conn, id, owner_user_id, now)
            if proposal["status"] == "declined":
                return proposal
            if proposal["status"] == "created":
                raise ProposalRefusal("proposal_already_created")
            if proposal["status"] == "expired":
                raise ProposalRefusal("proposal_expired")
            return self._stamp(conn, id, "declined", now)

    def confirm(self, id: str, owner_user_id: str, cap: int, schedule_id: str) -> tuple[dict[str, Any], bool]:
        now = datetime.now(UTC)
        with self._engine.begin() as conn:
            proposal = self._lock_owned(conn, id, owner_user_id, now)
            if proposal["status"] == "created":
                if not agent_owned_on(conn, proposal["agent_id"], owner_user_id):
                    raise ProposalRefusal("agent_not_found", 404)
                return proposal, False
            if proposal["status"] == "declined":
                raise ProposalRefusal("proposal_declined")
            if proposal["status"] == "expired":
                raise ProposalRefusal("proposal_expired")
            lock_agent_shared_on(conn, proposal["agent_id"])
            blocked = agent_block_reason_on(conn, proposal["agent_id"], owner_user_id)
            if blocked is not None:
                raise ProposalRefusal(blocked, 404 if blocked == "agent_not_found" else 409)
            outcome = insert_within_cap_on(
                conn,
                cap,
                id=schedule_id,
                agent_id=proposal["agent_id"],
                name=proposal["name"],
                schedule=proposal["schedule"],
                prompt=proposal["prompt"],
                timezone=proposal["timezone"],
            )
            if outcome == "limit":
                raise ProposalRefusal("schedule_limit", 400)
            if outcome == "name_taken":
                raise ProposalRefusal("schedule_name_taken", 409)
            return self._stamp(conn, id, "created", now, schedule_id), True
