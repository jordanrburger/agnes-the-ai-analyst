from __future__ import annotations

import uuid
from collections.abc import Iterable
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

_COLUMNS = "id, lead_agent_id, name, created_by_user_id, created_at, updated_at"


class AgentUnitsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def for_leads(self, agent_ids: Iterable[str]) -> dict[str, dict[str, Any]]:
        ids = sorted({a for a in agent_ids if a})
        if not ids:
            return {}
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(f"SELECT {_COLUMNS} FROM agent_units WHERE lead_agent_id = ANY(:ids)"), {"ids": ids}
                )
                .mappings()
                .all()
            )
        return {r["lead_agent_id"]: dict(r) for r in rows}

    def all_live(self) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT u.id, u.lead_agent_id, u.name, u.created_by_user_id, u.created_at, u.updated_at, "
                        "a.name AS lead_name, a.owner_user_id, a.status "
                        "FROM agent_units u JOIN agents a ON a.id = u.lead_agent_id "
                        "WHERE a.deleted_at IS NULL ORDER BY lower(u.name), u.id"
                    )
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def upsert_for_lead(self, lead_agent_id: str, *, name: str, created_by_user_id: str) -> dict[str, Any]:
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "INSERT INTO agent_units (id, lead_agent_id, name, created_by_user_id) "
                        "VALUES (:id, :lead, :name, :by) "
                        "ON CONFLICT (lead_agent_id) DO UPDATE SET name = EXCLUDED.name, updated_at = now() "
                        f"RETURNING {_COLUMNS}"
                    ),
                    {
                        "id": f"au_{uuid.uuid4().hex[:16]}",
                        "lead": lead_agent_id,
                        "name": name,
                        "by": created_by_user_id,
                    },
                )
                .mappings()
                .one()
            )
        return dict(row)

    def delete_for_lead(self, lead_agent_id: str) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text("DELETE FROM agent_units WHERE lead_agent_id = :lead"), {"lead": lead_agent_id}
            )
        return bool(result.rowcount)
