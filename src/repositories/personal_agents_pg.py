from __future__ import annotations

from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from src.agent_instruction_history import RevisionMeta, audit_revision, record_revision_on


class PersonalAgentsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def lock_user(self, conn: Connection, user_id: str) -> None:
        conn.execute(
            sa.text("SELECT pg_advisory_xact_lock(hashtext('personal_agents:' || CAST(:uid AS TEXT)))"),
            {"uid": user_id},
        )

    def get(self, user_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return self.get_in(conn, user_id)

    def get_in(self, conn: Connection, user_id: str) -> dict[str, Any] | None:
        row = (
            conn.execute(sa.text("SELECT * FROM personal_agents WHERE user_id = :uid"), {"uid": user_id})
            .mappings()
            .first()
        )
        return dict(row) if row else None

    def get_by_agent(self, agent_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text("SELECT * FROM personal_agents WHERE agent_id = :aid"), {"aid": agent_id})
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def is_personal_agent(self, agent_id: str) -> bool:
        return self.get_by_agent(agent_id) is not None

    def personal_agent_ids(self, agent_ids: list[str]) -> set[str]:
        ids = sorted(set(agent_ids))
        if not ids:
            return set()
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text("SELECT agent_id FROM personal_agents WHERE agent_id = ANY(:ids)"), {"ids": ids}
            ).all()
        return {r[0] for r in rows}

    def insert(self, conn: Connection, user_id: str, agent_id: str) -> None:
        conn.execute(
            sa.text("INSERT INTO personal_agents (user_id, agent_id) VALUES (:uid, :aid) ON CONFLICT DO NOTHING"),
            {"uid": user_id, "aid": agent_id},
        )

    def rebind(self, conn: Connection, user_id: str, agent_id: str) -> None:
        conn.execute(
            sa.text("UPDATE personal_agents SET agent_id = :aid, updated_at = CURRENT_TIMESTAMP WHERE user_id = :uid"),
            {"uid": user_id, "aid": agent_id},
        )

    def set_about(self, user_id: str, about: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE personal_agents SET about = :about, updated_at = CURRENT_TIMESTAMP WHERE user_id = :uid"
                ),
                {"uid": user_id, "about": about or None},
            )

    def set_state(self, user_id: str, state: str, reason: str | None = None) -> dict[str, Any] | None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE personal_agents SET state = :state, paused_reason = :reason, "
                    "updated_at = CURRENT_TIMESTAMP WHERE user_id = :uid"
                ),
                {"state": state, "reason": reason if state == "paused" else None, "uid": user_id},
            )
            return self.get_in(conn, user_id)

    def claim_budget_notice(self, user_id: str, period: str) -> bool:
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    "UPDATE personal_agents SET budget_notice_period = :period "
                    "WHERE user_id = :uid AND budget_notice_period IS DISTINCT FROM :period RETURNING user_id"
                ),
                {"uid": user_id, "period": period},
            ).first()
        return row is not None

    def list_active_user_ids(self) -> list[str]:
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text("SELECT user_id FROM personal_agents WHERE state = 'active' ORDER BY user_id"))
            return [str(row[0]) for row in rows]

    def refresh_agent_prompts(self, prompt: str, previous: tuple[str, ...] = ()) -> int:
        revisions = []
        with self._engine.begin() as conn:
            stale = conn.execute(
                sa.text(
                    "SELECT id, system_prompt FROM agents "
                    "WHERE id IN (SELECT agent_id FROM personal_agents) "
                    "AND (system_prompt IS NULL OR btrim(system_prompt) = '' "
                    "OR system_prompt = ANY(CAST(:previous AS TEXT[]))) "
                    "ORDER BY id FOR UPDATE"
                ),
                {"previous": [text for text in previous if text != prompt]},
            ).all()
            for agent_id, old_prompt in stale:
                conn.execute(
                    sa.text("UPDATE agents SET system_prompt = :prompt, updated_at = CURRENT_TIMESTAMP WHERE id = :id"),
                    {"prompt": prompt, "id": agent_id},
                )
                revisions.append(record_revision_on(conn, agent_id, old_prompt, prompt, RevisionMeta(source="import")))
        for revision in revisions:
            audit_revision(revision)
        return len(stale)
