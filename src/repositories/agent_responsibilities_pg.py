from __future__ import annotations

from collections.abc import Iterable
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

_COLUMNS = (
    "r.agent_id, r.position, r.text, r.proposed_by, r.approved_by, r.approved_at, "
    "u.name AS approved_by_name, u.email AS approved_by_email"
)


class AgentResponsibilitiesPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def for_agents(self, agent_ids: Iterable[str]) -> dict[str, list[dict[str, Any]]]:
        ids = sorted({a for a in agent_ids if a})
        if not ids:
            return {}
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT {_COLUMNS} FROM agent_responsibilities r "
                        "LEFT JOIN users u ON u.id = r.approved_by "
                        "WHERE r.agent_id = ANY(:ids) ORDER BY r.agent_id, r.position"
                    ),
                    {"ids": ids},
                )
                .mappings()
                .all()
            )
        out: dict[str, list[dict[str, Any]]] = {}
        for r in rows:
            out.setdefault(r["agent_id"], []).append(dict(r))
        return out

    def all_rows(self) -> dict[str, list[dict[str, Any]]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT {_COLUMNS} FROM agent_responsibilities r "
                        "LEFT JOIN users u ON u.id = r.approved_by ORDER BY r.agent_id, r.position"
                    )
                )
                .mappings()
                .all()
            )
        out: dict[str, list[dict[str, Any]]] = {}
        for r in rows:
            out.setdefault(r["agent_id"], []).append(dict(r))
        return out

    def replace(self, agent_id: str, items: list[dict[str, Any]]) -> None:
        with self._engine.begin() as conn:
            conn.execute(sa.text("DELETE FROM agent_responsibilities WHERE agent_id = :a"), {"a": agent_id})
            if items:
                conn.execute(
                    sa.text(
                        "INSERT INTO agent_responsibilities "
                        "(agent_id, position, text, proposed_by, approved_by, approved_at) "
                        "VALUES (:agent_id, :position, :text, :proposed_by, :approved_by, :approved_at)"
                    ),
                    [
                        {
                            "agent_id": agent_id,
                            "position": position,
                            "text": item["text"],
                            "proposed_by": item.get("proposed_by"),
                            "approved_by": item.get("approved_by"),
                            "approved_at": item.get("approved_at"),
                        }
                        for position, item in enumerate(items)
                    ],
                )
