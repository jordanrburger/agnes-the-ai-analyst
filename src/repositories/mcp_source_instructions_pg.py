from __future__ import annotations

from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

_COLUMNS = (
    "source_id",
    "received_text",
    "received_sha",
    "received_chars",
    "received_at",
    "approved_text",
    "approved_sha",
    "approved_by",
    "approved_at",
)

_SELECT = f"SELECT {', '.join(_COLUMNS)} FROM mcp_source_instructions WHERE source_id IN :ids"

_RECORD_RECEIVED = (
    "INSERT INTO mcp_source_instructions AS t (source_id, received_text, received_sha, received_chars, received_at) "
    "SELECT CAST(:s AS VARCHAR), CAST(:text AS TEXT), CAST(:sha AS VARCHAR), CAST(:chars AS INTEGER), "
    "CAST(:at AS TIMESTAMPTZ) WHERE EXISTS (SELECT 1 FROM mcp_sources WHERE id = CAST(:s AS VARCHAR)) "
    "ON CONFLICT (source_id) DO UPDATE SET received_text = EXCLUDED.received_text, "
    "received_sha = EXCLUDED.received_sha, received_chars = EXCLUDED.received_chars, "
    "received_at = EXCLUDED.received_at "
    "WHERE t.received_sha IS DISTINCT FROM EXCLUDED.received_sha AND t.received_at <= EXCLUDED.received_at"
)


def _bound(conn: Connection, timeout_ms: int | None) -> None:
    if timeout_ms:
        conn.execute(sa.text("SELECT set_config('statement_timeout', :v, true)"), {"v": f"{int(timeout_ms)}ms"})


def _to_dict(row: Any) -> dict[str, Any]:
    return dict(zip(_COLUMNS, row, strict=True))


class MCPSourceInstructionsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    def record_received(
        self,
        source_id: str,
        text: str,
        sha: str,
        chars: int,
        at: datetime,
        *,
        timeout_ms: int | None = None,
    ) -> None:
        with self._engine.begin() as conn:
            _bound(conn, timeout_ms)
            conn.execute(
                sa.text(_RECORD_RECEIVED),
                {"s": source_id, "text": text, "sha": sha, "chars": chars, "at": at},
            )

    def get(self, source_id: str) -> dict[str, Any] | None:
        return self.get_many([source_id]).get(source_id)

    def get_many(self, source_ids: list[str], *, timeout_ms: int | None = None) -> dict[str, dict[str, Any]]:
        ids = [i for i in dict.fromkeys(source_ids) if i]
        if not ids:
            return {}
        stmt = sa.text(_SELECT).bindparams(sa.bindparam("ids", expanding=True))
        with self._engine.begin() as conn:
            _bound(conn, timeout_ms)
            rows = conn.execute(stmt, {"ids": ids}).all()
        return {row[0]: _to_dict(row) for row in rows}

    def delete(self, source_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(sa.text("DELETE FROM mcp_source_instructions WHERE source_id = :s"), {"s": source_id})

    def approve(self, source_id: str, sha: str, approved_by: str, at: datetime) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE mcp_source_instructions SET approved_text = received_text, "
                    "approved_sha = received_sha, approved_by = :by, approved_at = :at "
                    "WHERE source_id = :s AND received_sha = :sha"
                ),
                {"s": source_id, "sha": sha, "by": approved_by, "at": at},
            )
        return result.rowcount == 1

    def revoke(self, source_id: str) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE mcp_source_instructions SET approved_text = NULL, approved_sha = NULL, "
                    "approved_by = NULL, approved_at = NULL WHERE source_id = :s AND approved_sha IS NOT NULL"
                ),
                {"s": source_id},
            )
        return result.rowcount == 1
