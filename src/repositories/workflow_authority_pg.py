from __future__ import annotations

import json
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError

from src.repositories.workflow_locks import lock_workflow
from src.workflows.errors import ConsentExists, WorkflowError, new_id


def _row(mapping: Any) -> dict[str, Any] | None:
    return dict(mapping) if mapping is not None else None


class WorkflowAuthorityPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def grant_consent(
        self,
        *,
        artifact_id: str,
        person_user_id: str,
        connection_ref: str,
        scope: dict[str, Any],
        expires_at: datetime | None,
        succession_allowed: bool,
    ) -> dict[str, Any]:
        consent_id = new_id("wfc")
        try:
            with self._engine.begin() as conn:
                lock_workflow(conn, artifact_id)
                locked = conn.execute(
                    sa.text("SELECT 1 FROM workflows WHERE artifact_id = :id FOR UPDATE"), {"id": artifact_id}
                ).first()
                if locked is None:
                    raise WorkflowError("no such workflow")
                conn.execute(
                    sa.text(
                        "INSERT INTO workflow_consents (id, artifact_id, person_user_id, connection_ref, scope, "
                        "succession_allowed, expires_at) VALUES (:id, :artifact_id, :person, :connection, "
                        "CAST(:scope AS jsonb), :succession, :expires)"
                    ),
                    {
                        "id": consent_id,
                        "artifact_id": artifact_id,
                        "person": person_user_id,
                        "connection": connection_ref,
                        "scope": json.dumps(scope),
                        "succession": succession_allowed,
                        "expires": expires_at,
                    },
                )
                conn.execute(
                    sa.text(
                        "UPDATE workflows SET authority_epoch = authority_epoch + 1, updated_at = CURRENT_TIMESTAMP "
                        "WHERE artifact_id = :id"
                    ),
                    {"id": artifact_id},
                )
        except IntegrityError as exc:
            raise ConsentExists("this person already has a live consent for that connection") from exc
        created = self.get_consent(consent_id)
        assert created is not None
        return created

    def get_consent(self, consent_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return _row(
                conn.execute(sa.text("SELECT * FROM workflow_consents WHERE id = :id"), {"id": consent_id})
                .mappings()
                .first()
            )

    def revoke_consent(self, consent_id: str, revoked_by: str) -> dict[str, Any] | None:
        with self._engine.begin() as conn:
            owner_workflow = conn.execute(
                sa.text("SELECT artifact_id FROM workflow_consents WHERE id = :id"), {"id": consent_id}
            ).scalar()
            if owner_workflow is None:
                return None
            lock_workflow(conn, owner_workflow)
            conn.execute(
                sa.text("SELECT 1 FROM workflows WHERE artifact_id = :id FOR UPDATE"), {"id": owner_workflow}
            ).all()
            row = (
                conn.execute(
                    sa.text(
                        "UPDATE workflow_consents SET revoked_at = CURRENT_TIMESTAMP, revoked_by = :by "
                        "WHERE id = :id AND revoked_at IS NULL RETURNING *"
                    ),
                    {"id": consent_id, "by": revoked_by},
                )
                .mappings()
                .first()
            )
            if row is None:
                return None
            conn.execute(
                sa.text(
                    "UPDATE workflows SET authority_epoch = authority_epoch + 1, updated_at = CURRENT_TIMESTAMP "
                    "WHERE artifact_id = :id"
                ),
                {"id": row["artifact_id"]},
            )
            return dict(row)

    def live_consents(self, artifact_id: str, now: datetime) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT * FROM workflow_consents WHERE artifact_id = :id AND revoked_at IS NULL "
                    "AND (expires_at IS NULL OR expires_at > :now) ORDER BY granted_at"
                ),
                {"id": artifact_id, "now": now},
            ).mappings()
            return [dict(r) for r in rows]

    def set_deputy(
        self, artifact_id: str, deputy_user_id: str, granted_by: str | None, ends_at: datetime
    ) -> dict[str, Any]:
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "INSERT INTO workflow_deputies (artifact_id, deputy_user_id, granted_by, ends_at) "
                        "VALUES (:a, :d, :by, :ends) ON CONFLICT (artifact_id, deputy_user_id) DO UPDATE "
                        "SET granted_by = EXCLUDED.granted_by, ends_at = EXCLUDED.ends_at, "
                        "granted_at = CURRENT_TIMESTAMP RETURNING *"
                    ),
                    {"a": artifact_id, "d": deputy_user_id, "by": granted_by, "ends": ends_at},
                )
                .mappings()
                .one()
            )
        return dict(row)

    def remove_deputy(self, artifact_id: str, deputy_user_id: str) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text("DELETE FROM workflow_deputies WHERE artifact_id = :a AND deputy_user_id = :d"),
                {"a": artifact_id, "d": deputy_user_id},
            )
        return bool(result.rowcount)

    def active_deputies(self, artifact_id: str, now: datetime) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT * FROM workflow_deputies WHERE artifact_id = :a AND ends_at > :now ORDER BY granted_at"
                ),
                {"a": artifact_id, "now": now},
            ).mappings()
            return [dict(r) for r in rows]

    def is_active_deputy(self, artifact_id: str, user_id: str, now: datetime) -> bool:
        with self._engine.connect() as conn:
            return bool(
                conn.execute(
                    sa.text(
                        "SELECT 1 FROM workflow_deputies WHERE artifact_id = :a AND deputy_user_id = :d "
                        "AND ends_at > :now"
                    ),
                    {"a": artifact_id, "d": user_id, "now": now},
                ).first()
            )

    def record_deputy_event(
        self, *, artifact_id: str, deputy_user_id: str, action: str, run_id: str | None, detail: dict[str, Any]
    ) -> str:
        event_id = new_id("wfe")
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO workflow_deputy_events (id, artifact_id, deputy_user_id, action, run_id, detail) "
                    "VALUES (:id, :a, :d, :action, :run, CAST(:detail AS jsonb))"
                ),
                {
                    "id": event_id,
                    "a": artifact_id,
                    "d": deputy_user_id,
                    "action": action,
                    "run": run_id,
                    "detail": json.dumps(detail),
                },
            )
        return event_id

    def mark_owner_notified(self, event_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE workflow_deputy_events SET owner_notified_at = CURRENT_TIMESTAMP WHERE id = :id"),
                {"id": event_id},
            )

    def deputy_events(self, artifact_id: str, limit: int = 100) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text("SELECT * FROM workflow_deputy_events WHERE artifact_id = :a ORDER BY at DESC LIMIT :limit"),
                {"a": artifact_id, "limit": limit},
            ).mappings()
            return [dict(r) for r in rows]
