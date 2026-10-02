"""Repository for agent-run artifact metadata (v97, agent-api V1b).

Each row is metadata only — the blob itself lives in the object store
under ``object_key``; this table backs listing + download-redirect
lookups scoped to a chat session.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import duckdb


class AgentArtifactsRepository:
    def __init__(self, conn: duckdb.DuckDBPyConnection):
        self.conn = conn

    def _row_to_dict(self, row) -> dict[str, Any] | None:
        if not row:
            return None
        columns = [desc[0] for desc in self.conn.description]
        return dict(zip(columns, row))

    def _rows_to_dicts(self, rows) -> list[dict[str, Any]]:
        if not rows:
            return []
        columns = [desc[0] for desc in self.conn.description]
        return [dict(zip(columns, r)) for r in rows]

    def create(
        self,
        id: str,
        session_id: str,
        agent_id: str | None,
        owner_user_id: str,
        filename: str,
        object_key: str,
        size_bytes: int,
        content_type: str | None,
        md5: str | None,
        turn_id: str | None = None,
    ) -> None:
        """``turn_id`` has no column on this backend (``agent_artifacts.
        turn_id`` is PG-only, migration ``0184_agent_artifacts_turn_id``) —
        accepted and discarded so a caller shared across both backends does
        not have to branch on which one is active. A harvest that runs on
        the frozen DuckDB app-state backend still records the file; it just
        cannot report which turn produced it."""
        self.conn.execute(
            """INSERT INTO agent_artifacts
            (id, session_id, agent_id, owner_user_id, filename, object_key,
             size_bytes, content_type, md5, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            [
                id,
                session_id,
                agent_id,
                owner_user_id,
                filename,
                object_key,
                size_bytes,
                content_type,
                md5,
                datetime.now(UTC),
            ],
        )

    def get(self, id: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM agent_artifacts WHERE id = ?", [id]).fetchone()
        return self._row_to_dict(row)

    def list_for_session(self, session_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            # `id` breaks ties on `created_at`: one harvest writes several
            # rows with the same timestamp, and the listing route pages on
            # this order — an unstable order there would skip or repeat rows
            # across pages.
            "SELECT * FROM agent_artifacts WHERE session_id = ? ORDER BY created_at, id",
            [session_id],
        ).fetchall()
        return self._rows_to_dicts(rows)

    def page_for_session(
        self,
        session_id: str,
        *,
        limit: int,
        after: tuple | None = None,
    ) -> tuple[list[dict[str, Any]], bool]:
        """One keyset page of `session_id`'s artifacts, oldest first, plus
        whether more rows follow.

        `after` is the `(created_at, id)` of the last row of the previous page
        — the same total order `list_for_session` returns. The predicate is
        spelled out (`created_at > ? OR (created_at = ? AND id > ?)`) rather
        than as a row comparison so both backends run the identical shape.

        The bound is pushed into the QUERY, not applied to a materialized
        list: a session harvests on every turn, so reading every row to return
        50 of them grew with the session (Devin review round 4). `limit + 1` is
        fetched to answer `has_more` without a second count query.
        """
        sql = "SELECT * FROM agent_artifacts WHERE session_id = ?"
        params: list[Any] = [session_id]
        if after is not None:
            sql += " AND (created_at > ? OR (created_at = ? AND id > ?))"
            params.extend([after[0], after[0], after[1]])
        sql += " ORDER BY created_at, id LIMIT ?"
        params.append(limit + 1)
        rows = self.conn.execute(sql, params).fetchall()
        page = self._rows_to_dicts(rows)
        has_more = len(page) > limit
        return page[:limit], has_more

    def list_for_agent(self, agent_id: str) -> list[dict[str, Any]]:
        """Every artifact row across every session of `agent_id` — used by
        the `DELETE /api/v1/agents/{id}` cascade (C14, V1b Task 8) to find
        the object-store blobs to delete before dropping the rows."""
        rows = self.conn.execute(
            "SELECT * FROM agent_artifacts WHERE agent_id = ? ORDER BY created_at",
            [agent_id],
        ).fetchall()
        return self._rows_to_dicts(rows)

    def delete_for_agent(self, agent_id: str) -> None:
        """Delete every artifact row for `agent_id`. Blob deletion from the
        object store is the caller's responsibility (see
        `list_for_agent`) — this only removes the metadata rows."""
        self.conn.execute("DELETE FROM agent_artifacts WHERE agent_id = ?", [agent_id])
