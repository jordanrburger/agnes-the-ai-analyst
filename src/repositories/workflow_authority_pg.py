from __future__ import annotations

import json
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import IntegrityError

from src.repositories.workflow_locks import lock_root, lock_workflow
from src.workflows.errors import ConsentExists, NotEligible, WorkflowError, new_id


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

    def revoke_consent(
        self, consent_id: str, revoked_by: str, pause_if_active_reason: str | None = None
    ) -> dict[str, Any] | None:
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
            if pause_if_active_reason is not None:
                conn.execute(
                    sa.text(
                        "UPDATE workflows SET paused_at = CURRENT_TIMESTAMP, paused_reason = :reason "
                        "WHERE artifact_id = :id AND paused_at IS NULL AND EXISTS (SELECT 1 FROM "
                        "workflow_activations a WHERE a.artifact_id = workflows.artifact_id AND a.state = 'active')"
                    ),
                    {"id": row["artifact_id"], "reason": pause_if_active_reason},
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
            lock_workflow(conn, artifact_id)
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
            lock_workflow(conn, artifact_id)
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
        with self._engine.begin() as conn:
            return self.record_deputy_event_in(
                conn,
                artifact_id=artifact_id,
                deputy_user_id=deputy_user_id,
                action=action,
                run_id=run_id,
                detail=detail,
            )

    def record_deputy_event_in(
        self,
        conn: Connection,
        *,
        artifact_id: str,
        deputy_user_id: str,
        action: str,
        run_id: str | None,
        detail: dict[str, Any],
    ) -> str:
        event_id = new_id("wfe")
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

    def list_consents(self, artifact_id: str, now: datetime) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT *, (revoked_at IS NULL AND (expires_at IS NULL OR expires_at > :now)) AS live "
                    "FROM workflow_consents WHERE artifact_id = :id ORDER BY granted_at DESC"
                ),
                {"id": artifact_id, "now": now},
            ).mappings()
            return [dict(r) for r in rows]

    def lapse_consents_in(self, conn: Connection, artifact_id: str) -> int:
        lock_workflow(conn, artifact_id)
        result = conn.execute(
            sa.text(
                "UPDATE workflow_consents SET revoked_at = CURRENT_TIMESTAMP, revoked_by = 'handover' "
                "WHERE artifact_id = :id AND revoked_at IS NULL AND NOT succession_allowed"
            ),
            {"id": artifact_id},
        )
        return int(result.rowcount or 0)

    def clear_deputies_in(self, conn: Connection, artifact_id: str) -> int:
        lock_workflow(conn, artifact_id)
        result = conn.execute(sa.text("DELETE FROM workflow_deputies WHERE artifact_id = :id"), {"id": artifact_id})
        return int(result.rowcount or 0)

    def void_open_approvals_in(self, conn: Connection, artifact_id: str) -> int:
        lock_workflow(conn, artifact_id)
        roots = (
            conn.execute(
                sa.text(
                    "SELECT DISTINCT a.root_run_id FROM workflow_approvals a "
                    "JOIN workflow_invocations i ON i.id = a.invocation_id "
                    "JOIN workflow_runs r ON r.id = i.run_id "
                    "WHERE r.artifact_id = :id AND a.state IN ('pending', 'approved') ORDER BY a.root_run_id"
                ),
                {"id": artifact_id},
            )
            .scalars()
            .all()
        )
        total = 0
        for root in roots:
            lock_root(conn, root)
            result = conn.execute(
                sa.text(
                    "UPDATE workflow_approvals SET state = 'cancelled' WHERE state IN ('pending', 'approved') "
                    "AND root_run_id = :root AND invocation_id IN (SELECT i.id FROM workflow_invocations i "
                    "JOIN workflow_runs r ON r.id = i.run_id WHERE r.artifact_id = :id)"
                ),
                {"root": root, "id": artifact_id},
            )
            total += int(result.rowcount or 0)
        return total

    @staticmethod
    def require_active_deputy_in(conn: Connection, artifact_id: str, user_id: str) -> None:
        held = conn.execute(
            sa.text(
                "SELECT 1 FROM workflow_deputies WHERE artifact_id = :a AND deputy_user_id = :d "
                "AND ends_at > CURRENT_TIMESTAMP"
            ),
            {"a": artifact_id, "d": user_id},
        ).first()
        if held is None:
            raise NotEligible("the deputy grant ended")

    def pause_workflow(
        self,
        artifact_id: str,
        reason: str,
        *,
        deputy_user_id: str | None = None,
        detail: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with self._engine.begin() as conn:
            lock_workflow(conn, artifact_id)
            if deputy_user_id is not None:
                self.require_active_deputy_in(conn, artifact_id, deputy_user_id)
            row = (
                conn.execute(
                    sa.text("SELECT paused_at, paused_reason FROM workflows WHERE artifact_id = :id FOR UPDATE"),
                    {"id": artifact_id},
                )
                .mappings()
                .first()
            )
            if row is None:
                raise WorkflowError("no such workflow")
            changed = row["paused_at"] is None
            if changed:
                conn.execute(
                    sa.text(
                        "UPDATE workflows SET paused_at = CURRENT_TIMESTAMP, paused_reason = :reason, "
                        "updated_at = CURRENT_TIMESTAMP WHERE artifact_id = :id"
                    ),
                    {"id": artifact_id, "reason": reason},
                )
            event_id = None
            if deputy_user_id is not None:
                event_id = self.record_deputy_event_in(
                    conn,
                    artifact_id=artifact_id,
                    deputy_user_id=deputy_user_id,
                    action="pause",
                    run_id=None,
                    detail={**(detail or {}), "changed": changed},
                )
            return {
                "changed": changed,
                "paused_reason": reason if changed else row["paused_reason"],
                "event_id": event_id,
            }

    def resume_workflow(
        self,
        artifact_id: str,
        *,
        allowed_reasons: tuple[str, ...],
        deputy_user_id: str | None = None,
        detail: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with self._engine.begin() as conn:
            lock_workflow(conn, artifact_id)
            if deputy_user_id is not None:
                self.require_active_deputy_in(conn, artifact_id, deputy_user_id)
            row = (
                conn.execute(
                    sa.text(
                        "SELECT w.paused_at, w.paused_reason, a.status FROM workflows w "
                        "JOIN artifacts a ON a.id = w.artifact_id WHERE w.artifact_id = :id FOR UPDATE OF w"
                    ),
                    {"id": artifact_id},
                )
                .mappings()
                .first()
            )
            if row is None:
                raise WorkflowError("no such workflow")
            if row["status"] == "trashed":
                raise NotEligible("restore the workflow from the bin first")
            changed = row["paused_at"] is not None
            if changed and row["paused_reason"] not in allowed_reasons:
                raise NotEligible(f"a workflow paused because of {row['paused_reason']} is resumed by its owner")
            if changed:
                conn.execute(
                    sa.text(
                        "UPDATE workflows SET paused_at = NULL, paused_reason = NULL, updated_at = CURRENT_TIMESTAMP "
                        "WHERE artifact_id = :id"
                    ),
                    {"id": artifact_id},
                )
            event_id = None
            if deputy_user_id is not None:
                event_id = self.record_deputy_event_in(
                    conn,
                    artifact_id=artifact_id,
                    deputy_user_id=deputy_user_id,
                    action="resume",
                    run_id=None,
                    detail={**(detail or {}), "changed": changed},
                )
            return {"changed": changed, "event_id": event_id}
