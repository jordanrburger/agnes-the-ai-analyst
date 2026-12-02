from __future__ import annotations

import json
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from src.workflows.locks import lock_workflow


def _row(mapping: Any) -> dict[str, Any] | None:
    return dict(mapping) if mapping is not None else None


class WorkflowsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def create_in(self, conn: Connection, artifact_id: str, owner_user_id: str, schema_version: int) -> None:
        artifact = conn.execute(
            sa.text("SELECT owner_user_id, status, import_state FROM artifacts WHERE id = :id FOR UPDATE"),
            {"id": artifact_id},
        ).first()
        if artifact is not None and artifact[2] is not None:
            from src.workflows.errors import NotEligible

            raise NotEligible("an artifact that is still being imported cannot become a workflow")
        owner = artifact[0] if artifact is not None else owner_user_id
        trashed = artifact is not None and artifact[1] == "trashed"
        conn.execute(
            sa.text(
                "INSERT INTO workflows (artifact_id, owner_user_id, schema_version, paused_at, paused_reason) "
                "VALUES (:artifact_id, :owner, :schema_version, "
                "CASE WHEN :trashed THEN CURRENT_TIMESTAMP END, CASE WHEN :trashed THEN 'trashed' END)"
            ),
            {"artifact_id": artifact_id, "owner": owner, "schema_version": schema_version, "trashed": trashed},
        )

    def add_version_in(
        self,
        conn: Connection,
        *,
        artifact_id: str,
        version_number: int,
        definition: dict[str, Any],
        digest: str,
        schema_version: int,
        contract_fingerprints: dict[str, str],
        created_by: str | None,
        restored_from: int | None = None,
    ) -> None:
        conn.execute(
            sa.text(
                "INSERT INTO workflow_versions (artifact_id, version_number, definition, digest, schema_version, "
                "contract_fingerprints, created_by, restored_from) VALUES (:artifact_id, :number, "
                "CAST(:definition AS jsonb), :digest, :schema_version, CAST(:fingerprints AS jsonb), :created_by, "
                ":restored_from)"
            ),
            {
                "artifact_id": artifact_id,
                "number": version_number,
                "definition": json.dumps(definition),
                "digest": digest,
                "schema_version": schema_version,
                "fingerprints": json.dumps(contract_fingerprints),
                "created_by": created_by,
                "restored_from": restored_from,
            },
        )
        conn.execute(
            sa.text("UPDATE workflows SET updated_at = CURRENT_TIMESTAMP WHERE artifact_id = :id"),
            {"id": artifact_id},
        )

    def get(self, artifact_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return _row(
                conn.execute(sa.text("SELECT * FROM workflows WHERE artifact_id = :id"), {"id": artifact_id})
                .mappings()
                .first()
            )

    def is_workflow(self, artifact_id: str) -> bool:
        return self.get(artifact_id) is not None

    def get_version(self, artifact_id: str, version_number: int) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return _row(
                conn.execute(
                    sa.text("SELECT * FROM workflow_versions WHERE artifact_id = :id AND version_number = :n"),
                    {"id": artifact_id, "n": version_number},
                )
                .mappings()
                .first()
            )

    def get_version_by_digest(self, artifact_id: str, digest: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return _row(
                conn.execute(
                    sa.text(
                        "SELECT * FROM workflow_versions WHERE artifact_id = :id AND digest = :digest "
                        "ORDER BY version_number DESC LIMIT 1"
                    ),
                    {"id": artifact_id, "digest": digest},
                )
                .mappings()
                .first()
            )

    def list_versions(self, artifact_id: str, limit: int = 50, before: int | None = None) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT artifact_id, version_number, digest, schema_version, contract_fingerprints, created_by, "
                    "restored_from, created_at FROM workflow_versions WHERE artifact_id = :id "
                    "AND (CAST(:before AS INTEGER) IS NULL OR version_number < :before) "
                    "ORDER BY version_number DESC LIMIT :limit"
                ),
                {"id": artifact_id, "before": before, "limit": limit},
            ).mappings()
            return [dict(r) for r in rows]

    def restored_from_map(self, artifact_id: str) -> dict[int, int | None]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text("SELECT version_number, restored_from FROM workflow_versions WHERE artifact_id = :id"),
                {"id": artifact_id},
            ).all()
            return {int(n): (int(r) if r is not None else None) for n, r in rows}

    def latest_version(self, artifact_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return _row(
                conn.execute(
                    sa.text(
                        "SELECT * FROM workflow_versions WHERE artifact_id = :id ORDER BY version_number DESC LIMIT 1"
                    ),
                    {"id": artifact_id},
                )
                .mappings()
                .first()
            )

    def list_workflows(self, limit: int = 500, offset: int = 0) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT w.artifact_id, w.owner_user_id, w.authority_epoch, w.paused_at, w.paused_reason, "
                    "w.created_at, w.updated_at, "
                    "(SELECT MAX(v.version_number) FROM workflow_versions v WHERE v.artifact_id = w.artifact_id) "
                    "AS latest_version, "
                    "(SELECT a.version_number FROM workflow_activations a WHERE a.artifact_id = w.artifact_id "
                    "AND a.state = 'active') AS active_version "
                    "FROM workflows w ORDER BY w.updated_at DESC, w.artifact_id LIMIT :limit OFFSET :offset"
                ),
                {"limit": limit, "offset": offset},
            ).mappings()
            return [dict(r) for r in rows]

    def version_outlines(self, pairs: list[tuple[str, int]]) -> dict[str, dict[str, Any]]:
        if not pairs:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT v.artifact_id, v.definition->'do' AS steps, v.definition->'trigger' AS trigger "
                    "FROM workflow_versions v WHERE (v.artifact_id, v.version_number) IN "
                    "(SELECT * FROM unnest(CAST(:ids AS VARCHAR[]), CAST(:versions AS INTEGER[])))"
                ),
                {"ids": [a for a, _ in pairs], "versions": [int(n) for _, n in pairs]},
            ).mappings()
            return {str(r["artifact_id"]): {"steps": r["steps"], "trigger": r["trigger"]} for r in rows}

    def list_workflows_after(self, limit: int, after: tuple[Any, str] | None = None) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT w.artifact_id, w.owner_user_id, w.authority_epoch, w.paused_at, w.paused_reason, "
                    "w.created_at, w.updated_at, "
                    "(SELECT MAX(v.version_number) FROM workflow_versions v WHERE v.artifact_id = w.artifact_id) "
                    "AS latest_version, "
                    "(SELECT a.version_number FROM workflow_activations a WHERE a.artifact_id = w.artifact_id "
                    "AND a.state = 'active') AS active_version, "
                    "(SELECT a.authority_epoch FROM workflow_activations a WHERE a.artifact_id = w.artifact_id "
                    "AND a.state = 'active') AS active_authority_epoch "
                    "FROM workflows w WHERE (CAST(:ts AS TIMESTAMPTZ) IS NULL "
                    "OR (w.updated_at, w.artifact_id) < (CAST(:ts AS TIMESTAMPTZ), CAST(:aid AS TEXT))) "
                    "ORDER BY w.updated_at DESC, w.artifact_id DESC LIMIT :limit"
                ),
                {"limit": limit, "ts": after[0] if after else None, "aid": after[1] if after else None},
            ).mappings()
            return [dict(r) for r in rows]

    def pause_in(self, conn: Connection, artifact_id: str, reason: str) -> bool:
        lock_workflow(conn, artifact_id)
        result = conn.execute(
            sa.text(
                "UPDATE workflows SET paused_at = CURRENT_TIMESTAMP, paused_reason = :reason, "
                "updated_at = CURRENT_TIMESTAMP WHERE artifact_id = :id AND paused_at IS NULL"
            ),
            {"id": artifact_id, "reason": reason},
        )
        return bool(result.rowcount)

    def pause(self, artifact_id: str, reason: str) -> bool:
        with self._engine.begin() as conn:
            return self.pause_in(conn, artifact_id, reason)

    def handover_in(
        self, conn: Connection, artifact_id: str, new_owner_user_id: str, expected_owner: str | None = None
    ) -> int | None:
        lock_workflow(conn, artifact_id)
        if expected_owner is not None:
            current = conn.execute(
                sa.text("SELECT owner_user_id FROM workflows WHERE artifact_id = :id"), {"id": artifact_id}
            ).scalar()
            if current != expected_owner:
                from src.workflows.errors import NotEligible

                raise NotEligible("only the workflow's owner hands it over")
        result = conn.execute(
            sa.text(
                "UPDATE workflows SET owner_user_id = :owner, authority_epoch = authority_epoch + 1, "
                "paused_at = COALESCE(paused_at, CURRENT_TIMESTAMP), "
                "paused_reason = COALESCE(paused_reason, 'ownership_transfer'), updated_at = CURRENT_TIMESTAMP "
                "WHERE artifact_id = :id RETURNING authority_epoch"
            ),
            {"id": artifact_id, "owner": new_owner_user_id},
        ).first()
        return int(result[0]) if result else None

    def bump_epoch_in(self, conn: Connection, artifact_id: str) -> int | None:
        lock_workflow(conn, artifact_id)
        row = conn.execute(
            sa.text(
                "UPDATE workflows SET authority_epoch = authority_epoch + 1, updated_at = CURRENT_TIMESTAMP "
                "WHERE artifact_id = :id RETURNING authority_epoch"
            ),
            {"id": artifact_id},
        ).first()
        return int(row[0]) if row else None

    def lock_in(self, conn: Connection, artifact_id: str) -> dict[str, Any] | None:
        return _row(
            conn.execute(sa.text("SELECT * FROM workflows WHERE artifact_id = :id FOR UPDATE"), {"id": artifact_id})
            .mappings()
            .first()
        )

    def version_pinned(self, artifact_id: str, version_number: int) -> bool:
        with self._engine.connect() as conn:
            return bool(
                conn.execute(
                    sa.text(
                        "SELECT 1 FROM workflow_activations WHERE artifact_id = :id AND version_number = :n LIMIT 1"
                    ),
                    {"id": artifact_id, "n": version_number},
                ).first()
            )

    def has_activations(self, artifact_id: str) -> bool:
        with self._engine.connect() as conn:
            return bool(
                conn.execute(
                    sa.text("SELECT 1 FROM workflow_activations WHERE artifact_id = :id LIMIT 1"),
                    {"id": artifact_id},
                ).first()
            )
