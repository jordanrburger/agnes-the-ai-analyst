from __future__ import annotations

from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine


class AgentAvatarsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def get_many(self, agent_ids: list[str]) -> dict[str, dict[str, Any]]:
        ids = sorted({str(a) for a in agent_ids})
        if not ids:
            return {}
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT agent_id, colour, accessory, shape, role, source, basis, updated_at "
                        "FROM agent_avatars WHERE agent_id = ANY(:ids)"
                    ),
                    {"ids": ids},
                )
                .mappings()
                .all()
            )
        return {r["agent_id"]: dict(r) for r in rows}

    def upsert(
        self,
        agent_id: str,
        *,
        colour: str,
        accessory: str,
        role: str | None,
        shape: str | None = None,
        source: str,
        basis: str | None,
    ) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO agent_avatars (agent_id, colour, accessory, shape, role, source, basis, updated_at) "
                    "VALUES (:agent_id, :colour, :accessory, :shape, :role, :source, :basis, CURRENT_TIMESTAMP) "
                    "ON CONFLICT (agent_id) DO UPDATE SET colour = EXCLUDED.colour, "
                    "accessory = EXCLUDED.accessory, shape = EXCLUDED.shape, role = EXCLUDED.role, source = EXCLUDED.source, "
                    "basis = EXCLUDED.basis, updated_at = CURRENT_TIMESTAMP "
                    "WHERE (agent_avatars.source <> 'owner' OR EXCLUDED.source = 'owner') "
                    "AND (EXCLUDED.source <> 'ai' OR agent_avatars.basis = EXCLUDED.basis) "
                    "AND (EXCLUDED.source <> 'auto' OR agent_avatars.basis IS DISTINCT FROM EXCLUDED.basis)"
                ),
                {
                    "agent_id": agent_id,
                    "colour": colour,
                    "accessory": accessory,
                    "shape": shape,
                    "role": role,
                    "source": source,
                    "basis": basis,
                },
            )

    def colour_counts(self) -> dict[tuple[str, str], int]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text("SELECT accessory, colour, COUNT(*) AS n FROM agent_avatars GROUP BY accessory, colour")
            ).all()
        return {(str(r.accessory), str(r.colour)): int(r.n) for r in rows}

    def delete(self, agent_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(sa.text("DELETE FROM agent_avatars WHERE agent_id = :agent_id"), {"agent_id": agent_id})
