from __future__ import annotations

import json
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

_COLUMNS = (
    "artifact_id, query_name, certified_query_id, certification_id, definition_hash, sql, parameters, inputs, "
    "locked_by, locked_at"
)


class ArtifactCertifiedLocksPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def keys(self, artifact_id: str) -> frozenset[tuple[str, str]]:
        with self._engine.connect() as conn:
            return self.keys_in(conn, artifact_id)

    def keys_in(self, conn: Connection, artifact_id: str) -> frozenset[tuple[str, str]]:
        rows = conn.execute(
            sa.text(
                "SELECT query_name, certified_query_id FROM artifact_certified_locks WHERE artifact_id = :artifact_id"
            ),
            {"artifact_id": artifact_id},
        ).all()
        return frozenset((r[0], r[1]) for r in rows)

    def get(self, artifact_id: str, query_name: str, certified_query_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        f"SELECT {_COLUMNS} FROM artifact_certified_locks WHERE artifact_id = :artifact_id "
                        "AND query_name = :query_name AND certified_query_id = :certified_query_id"
                    ),
                    {
                        "artifact_id": artifact_id,
                        "query_name": query_name,
                        "certified_query_id": certified_query_id,
                    },
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def for_names_in(
        self, conn: Connection, artifact_id: str, query_names: list[str]
    ) -> dict[tuple[str, str], dict[str, Any]]:
        rows = (
            conn.execute(
                sa.text(
                    f"SELECT {_COLUMNS} FROM artifact_certified_locks "
                    "WHERE artifact_id = :artifact_id AND query_name = ANY(:query_names)"
                ),
                {"artifact_id": artifact_id, "query_names": query_names},
            )
            .mappings()
            .all()
        )
        return {(r["query_name"], r["certified_query_id"]): dict(r) for r in rows}

    def overview(self, artifact_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        """
                        SELECT l.query_name, q.slug AS certified_query_slug, l.certification_id, c.certified_at,
                               l.locked_at, l.locked_by,
                               (c.revoked_at IS NOT NULL OR q.deleted_at IS NOT NULL) AS revoked,
                               (newest.id IS DISTINCT FROM l.certification_id
                                OR q.definition_hash <> l.definition_hash
                                OR q.owner_user_id IS DISTINCT FROM c.reference_owner_user_id) AS behind,
                               EXISTS (
                                 SELECT 1 FROM artifact_certified_query_usage u
                                 WHERE u.artifact_id = l.artifact_id AND u.query_name = l.query_name
                                   AND u.certified_query_id = l.certified_query_id
                               ) AS in_use
                        FROM artifact_certified_locks l
                        JOIN certified_queries q ON q.id = l.certified_query_id
                        JOIN certified_query_certifications c ON c.id = l.certification_id
                        LEFT JOIN LATERAL (
                          SELECT n.id FROM certified_query_certifications n
                          WHERE n.certified_query_id = l.certified_query_id AND n.revoked_at IS NULL
                          ORDER BY n.certified_at DESC, n.id DESC LIMIT 1
                        ) newest ON TRUE
                        WHERE l.artifact_id = :artifact_id
                        ORDER BY l.query_name, q.slug, l.certified_query_id
                        """
                    ),
                    {"artifact_id": artifact_id},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def put_certified_lock(
        self,
        conn: Connection,
        *,
        artifact_id: str,
        query_name: str,
        certification_id: str,
        definition: dict[str, Any],
        locked_by: str | None,
    ) -> None:
        conn.execute(
            sa.text(
                """
                INSERT INTO artifact_certified_locks
                  (artifact_id, query_name, certified_query_id, certification_id, definition_hash, sql, parameters,
                   inputs, locked_by)
                VALUES
                  (:artifact_id, :query_name, :certified_query_id, :certification_id, :definition_hash, :sql,
                   CAST(:parameters AS JSONB), CAST(:inputs AS JSONB), :locked_by)
                ON CONFLICT (artifact_id, query_name, certified_query_id) DO NOTHING
                """
            ),
            {
                "artifact_id": artifact_id,
                "query_name": query_name,
                "certified_query_id": definition["id"],
                "certification_id": certification_id,
                "definition_hash": definition["definition_hash"],
                "sql": definition["sql"],
                "parameters": json.dumps(definition["parameters"]),
                "inputs": json.dumps(definition["inputs"]),
                "locked_by": locked_by,
            },
        )

    def delete_certified_locks(self, conn: Connection, artifact_id: str, query_names: list[str]) -> int:
        return conn.execute(
            sa.text(
                "DELETE FROM artifact_certified_locks "
                "WHERE artifact_id = :artifact_id AND query_name = ANY(:query_names)"
            ),
            {"artifact_id": artifact_id, "query_names": query_names},
        ).rowcount
