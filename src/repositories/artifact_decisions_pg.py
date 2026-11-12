from __future__ import annotations

import json
from collections.abc import Callable
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import IntegrityError

from src.artifacts.ids import prefixed

_SELECT = (
    "SELECT d.*, "
    "(SELECT s.id FROM artifact_decisions s WHERE s.supersedes_id = d.id ORDER BY s.created_at LIMIT 1) "
    "AS superseded_by_id FROM artifact_decisions d"
)

_UPDATABLE = frozenset(
    {
        "title",
        "statement",
        "rationale",
        "outcome",
        "decided_by_user_id",
        "decided_by_name",
        "decided_at",
        "page_id",
        "version_number",
        "source_thread_ids",
        "supersedes_id",
    }
)


class SupersedeConflict(Exception):
    pass


def _row(mapping: Any) -> dict[str, Any] | None:
    if mapping is None:
        return None
    row = dict(mapping)
    if isinstance(row.get("source_thread_ids"), str):
        row["source_thread_ids"] = json.loads(row["source_thread_ids"])
    row["source_thread_ids"] = list(row.get("source_thread_ids") or [])
    return row


class ArtifactDecisionsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def create(
        self,
        artifact_id: str,
        *,
        title: str,
        statement: str,
        rationale: str,
        outcome: str,
        decided_by_user_id: str | None,
        decided_by_name: str | None,
        decided_at: datetime,
        version_number: int | None,
        source_thread_ids: list[str],
        supersedes_id: str | None,
        recorded_by: str | None,
        page_id: str | None = None,
        before_write: Callable[[Connection], None] | None = None,
    ) -> dict[str, Any]:
        decision_id = prefixed("adc")
        params = {
            "id": decision_id,
            "artifact_id": artifact_id,
            "title": title,
            "statement": statement,
            "rationale": rationale,
            "outcome": outcome,
            "decided_by_user_id": decided_by_user_id,
            "decided_by_name": decided_by_name,
            "decided_at": decided_at,
            "page_id": page_id,
            "version_number": version_number,
            "source_thread_ids": json.dumps(source_thread_ids),
            "supersedes_id": supersedes_id,
            "recorded_by": recorded_by,
        }
        try:
            with self._engine.begin() as conn:
                if before_write is not None:
                    before_write(conn)
                conn.execute(
                    sa.text(
                        "INSERT INTO artifact_decisions (id, artifact_id, title, statement, rationale, outcome, "
                        "decided_by_user_id, decided_by_name, decided_at, page_id, version_number, source_thread_ids, "
                        "supersedes_id, recorded_by) VALUES (:id, :artifact_id, :title, :statement, :rationale, "
                        ":outcome, :decided_by_user_id, :decided_by_name, :decided_at, :page_id, :version_number, "
                        "CAST(:source_thread_ids AS jsonb), :supersedes_id, :recorded_by)"
                    ),
                    params,
                )
        except IntegrityError as exc:
            raise self._conflict(exc) from exc
        created = self.get(artifact_id, decision_id)
        assert created is not None
        return created

    def import_decision(
        self,
        conn: Connection,
        ctx: Any,
        artifact_id: str,
        *,
        title: str,
        statement: str,
        rationale: str,
        outcome: str,
        decided_by_name: str | None,
        decided_at: datetime,
        version_number: int | None,
        source_thread_ids: list[str],
        supersedes_id: str | None,
        imported_created_at: datetime | None,
        imported_original_id: str,
        imported_recorder_name: str | None,
        page_id: str | None = None,
    ) -> str:
        if ctx.artifact_id != artifact_id:
            raise ValueError("the import context belongs to another artifact")
        ctx.fence(conn)
        decision_id = prefixed("adc")
        conn.execute(
            sa.text(
                "INSERT INTO artifact_decisions (id, artifact_id, title, statement, rationale, outcome, "
                "decided_by_user_id, decided_by_name, decided_at, page_id, version_number, source_thread_ids, "
                "supersedes_id, recorded_by, imported_author_name, imported_created_at, imported_original_id, "
                "imported_recorder_name) VALUES (:id, :artifact_id, :title, :statement, :rationale, :outcome, "
                "NULL, :decided_by_name, :decided_at, :page_id, :version_number, CAST(:source_thread_ids AS jsonb), "
                ":supersedes_id, :recorded_by, :iauthor, :icreated, :ioriginal, :irecorder)"
            ),
            {
                "id": decision_id,
                "artifact_id": artifact_id,
                "title": title,
                "statement": statement,
                "rationale": rationale,
                "outcome": outcome,
                "decided_by_name": decided_by_name,
                "decided_at": decided_at,
                "page_id": page_id,
                "version_number": version_number,
                "source_thread_ids": json.dumps(source_thread_ids),
                "supersedes_id": supersedes_id,
                "recorded_by": ctx.owner_user_id,
                "iauthor": decided_by_name,
                "icreated": imported_created_at,
                "ioriginal": imported_original_id,
                "irecorder": imported_recorder_name,
            },
        )
        return decision_id

    @staticmethod
    def _conflict(exc: IntegrityError) -> Exception:
        if "uq_artifact_decisions_supersedes" in str(exc.orig):
            return SupersedeConflict()
        return exc

    def get(self, artifact_id: str, decision_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(f"{_SELECT} WHERE d.id = :id AND d.artifact_id = :artifact_id"),
                    {"id": decision_id, "artifact_id": artifact_id},
                )
                .mappings()
                .first()
            )
        return _row(row)

    def list(self, artifact_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"{_SELECT} WHERE d.artifact_id = :artifact_id ORDER BY d.decided_at DESC, d.created_at DESC"
                    ),
                    {"artifact_id": artifact_id},
                )
                .mappings()
                .all()
            )
        return [row for row in (_row(r) for r in rows) if row is not None]

    def list_for_graph(self, artifact_id: str, limit: int) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT d.id, d.title, d.outcome, d.supersedes_id, "
                        "(SELECT s.id FROM artifact_decisions s WHERE s.supersedes_id = d.id "
                        "ORDER BY s.created_at LIMIT 1) AS superseded_by_id "
                        "FROM artifact_decisions d WHERE d.artifact_id = :artifact_id "
                        "ORDER BY d.decided_at DESC, d.created_at DESC LIMIT :limit"
                    ),
                    {"artifact_id": artifact_id, "limit": limit},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def index_text(self, artifact_id: str, *, field_chars: int, limit: int) -> str:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT left(title, :n), left(statement, :n), left(rationale, :n) FROM artifact_decisions "
                    "WHERE artifact_id = :artifact_id ORDER BY decided_at DESC, created_at DESC LIMIT :limit"
                ),
                {"artifact_id": artifact_id, "n": field_chars, "limit": limit},
            ).all()
        return " ".join(" ".join(part or "" for part in row) for row in rows)

    def index_stamp(self, artifact_id: str) -> str:
        with self._engine.connect() as conn:
            return str(
                conn.execute(
                    sa.text(
                        "SELECT count(*) || ':' || coalesce(max(updated_at)::text, '') FROM artifact_decisions "
                        "WHERE artifact_id = :artifact_id"
                    ),
                    {"artifact_id": artifact_id},
                ).scalar_one()
            )

    def count(self, artifact_id: str) -> int:
        with self._engine.connect() as conn:
            return int(
                conn.execute(
                    sa.text("SELECT count(*) FROM artifact_decisions WHERE artifact_id = :id"), {"id": artifact_id}
                ).scalar_one()
            )

    def update(
        self,
        artifact_id: str,
        decision_id: str,
        *,
        before_write: Callable[[Connection], None] | None = None,
        **fields: Any,
    ) -> dict[str, Any] | None:
        unknown = set(fields) - _UPDATABLE
        if unknown:
            raise ValueError(f"not updatable: {', '.join(sorted(unknown))}")
        if not fields:
            return self.get(artifact_id, decision_id)
        params: dict[str, Any] = {"id": decision_id, "artifact_id": artifact_id}
        assignments = []
        for key, value in fields.items():
            if key == "source_thread_ids":
                assignments.append("source_thread_ids = CAST(:source_thread_ids AS jsonb)")
                params[key] = json.dumps(value)
            else:
                assignments.append(f"{key} = :{key}")
                params[key] = value
        try:
            with self._engine.begin() as conn:
                if before_write is not None:
                    before_write(conn)
                result = conn.execute(
                    sa.text(
                        f"UPDATE artifact_decisions SET {', '.join(assignments)}, updated_at = current_timestamp "
                        "WHERE id = :id AND artifact_id = :artifact_id"
                    ),
                    params,
                )
        except IntegrityError as exc:
            raise self._conflict(exc) from exc
        if result.rowcount == 0:
            return None
        return self.get(artifact_id, decision_id)

    def delete(
        self, artifact_id: str, decision_id: str, *, before_write: Callable[[Connection], None] | None = None
    ) -> bool:
        with self._engine.begin() as conn:
            if before_write is not None:
                before_write(conn)
            result = conn.execute(
                sa.text("DELETE FROM artifact_decisions WHERE id = :id AND artifact_id = :artifact_id"),
                {"id": decision_id, "artifact_id": artifact_id},
            )
        return result.rowcount > 0
