from __future__ import annotations

from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine


class MCPSourceMemberAccessPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    def get(self, source_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    "SELECT source_id, allow_writes, updated_by, updated_at "
                    "FROM mcp_source_member_access WHERE source_id = :s"
                ),
                {"s": source_id},
            ).first()
        return _to_dict(row) if row else None

    def list_source_ids(self) -> set[str]:
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text("SELECT source_id FROM mcp_source_member_access")).all()
        return {r[0] for r in rows}

    def upsert(self, source_id: str, *, allow_writes: bool, actor_id: str) -> dict[str, Any]:
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    "INSERT INTO mcp_source_member_access (source_id, allow_writes, updated_by, updated_at) "
                    "VALUES (:s, :w, :u, CURRENT_TIMESTAMP) "
                    "ON CONFLICT (source_id) DO UPDATE SET "
                    "allow_writes = EXCLUDED.allow_writes, updated_by = EXCLUDED.updated_by, "
                    "updated_at = EXCLUDED.updated_at "
                    "RETURNING source_id, allow_writes, updated_by, updated_at"
                ),
                {"s": source_id, "w": bool(allow_writes), "u": actor_id},
            ).first()
        return _to_dict(row)

    def delete(self, source_id: str) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text("DELETE FROM mcp_source_member_access WHERE source_id = :s"), {"s": source_id}
            )
        return bool(result.rowcount)


def _to_dict(row: Any) -> dict[str, Any]:
    return {
        "source_id": row[0],
        "allow_writes": bool(row[1]),
        "updated_by": row[2],
        "updated_at": row[3].isoformat() if row[3] else None,
    }
