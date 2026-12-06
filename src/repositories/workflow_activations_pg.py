from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError

from src.repositories.workflow_authority_pg import confirm_instance_admin_in
from src.workflows.errors import (
    ActivationConflict,
    EpochMismatch,
    NotEligible,
    PayloadConflict,
    WorkflowPaused,
    new_id,
)
from src.workflows.locks import lock_workflow


def _row(mapping: Any) -> dict[str, Any] | None:
    return dict(mapping) if mapping is not None else None


class WorkflowActivationsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def activate(
        self,
        *,
        artifact_id: str,
        version_number: int,
        expected_digest: str,
        activated_by: str,
        expected_epoch: int,
        expect_current: str | None,
        pins: dict[str, Any],
        execution_snapshot: dict[str, Any],
        acknowledgements: list[Any],
        note: str | None = None,
        before_insert: Callable[[Any], None] | None = None,
        instance_admin: bool = False,
    ) -> dict[str, Any]:
        activation_id = new_id("wfa")
        with self._engine.begin() as conn:
            lock_workflow(conn, artifact_id)
            workflow = (
                conn.execute(
                    sa.text(
                        "SELECT owner_user_id, authority_epoch, paused_at FROM workflows "
                        "WHERE artifact_id = :id FOR UPDATE"
                    ),
                    {"id": artifact_id},
                )
                .mappings()
                .first()
            )
            if workflow is None:
                raise ActivationConflict("no such workflow")
            if workflow["paused_at"] is not None:
                raise WorkflowPaused("the workflow is paused")
            if instance_admin:
                confirm_instance_admin_in(conn, workflow["owner_user_id"], activated_by)
            elif activated_by != workflow["owner_user_id"]:
                raise NotEligible("only the workflow's owner activates it")
            if int(workflow["authority_epoch"]) != expected_epoch:
                raise EpochMismatch("the authority epoch moved since the readiness check")
            for pinned in (pins or {}).get("consents") or []:
                still = conn.execute(
                    sa.text(
                        "SELECT 1 FROM workflow_consents WHERE id = :id AND revoked_at IS NULL "
                        "AND (expires_at IS NULL OR expires_at > clock_timestamp())"
                    ),
                    {"id": pinned["consent_id"]},
                ).first()
                if still is None:
                    raise ActivationConflict("a consent this activation depends on has ended")
            self._borrowed_consents_live(conn, pins)
            version = (
                conn.execute(
                    sa.text("SELECT digest FROM workflow_versions WHERE artifact_id = :id AND version_number = :n"),
                    {"id": artifact_id, "n": version_number},
                )
                .mappings()
                .first()
            )
            if version is None:
                raise ActivationConflict("no such workflow version")
            if version["digest"] != expected_digest:
                raise PayloadConflict("the version's digest differs from the one that was checked")
            current = conn.execute(
                sa.text("SELECT id FROM workflow_activations WHERE artifact_id = :id AND state = 'active'"),
                {"id": artifact_id},
            ).scalar()
            if expect_current != current:
                raise ActivationConflict("the active activation changed since it was read")
            if before_insert is not None:
                before_insert(conn)
                self._borrowed_consents_live(conn, pins)
            conn.execute(
                sa.text(
                    "UPDATE workflow_activations SET state = 'superseded', retired_at = CURRENT_TIMESTAMP "
                    "WHERE artifact_id = :id AND state = 'active'"
                ),
                {"id": artifact_id},
            )
            try:
                conn.execute(
                    sa.text(
                        "INSERT INTO workflow_activations (id, artifact_id, version_number, definition_digest, "
                        "owner_user_id, activated_by, authority_epoch, pins, execution_snapshot, acknowledgements, note) "
                        "VALUES (:id, :artifact_id, :n, :digest, :owner, :by, :epoch, CAST(:pins AS jsonb), "
                        "CAST(:snapshot AS jsonb), CAST(:acks AS jsonb), :note)"
                    ),
                    {
                        "id": activation_id,
                        "artifact_id": artifact_id,
                        "n": version_number,
                        "digest": expected_digest,
                        "owner": workflow["owner_user_id"],
                        "by": activated_by,
                        "epoch": expected_epoch,
                        "pins": json.dumps(pins),
                        "snapshot": json.dumps(execution_snapshot),
                        "acks": json.dumps(acknowledgements),
                        "note": note,
                    },
                )
            except IntegrityError as exc:
                raise ActivationConflict("another activation won") from exc
        created = self.get(activation_id)
        assert created is not None
        return created

    def insert_test_snapshot_in(
        self,
        conn: Any,
        *,
        artifact_id: str,
        version_number: int,
        expected_digest: str,
        started_by: str,
        expected_epoch: int,
        pins: dict[str, Any],
        execution_snapshot: dict[str, Any],
        disclosure: list[Any],
    ) -> str:
        from src.workflows.shared_agents import copy_problem

        lock_workflow(conn, artifact_id)
        workflow = (
            conn.execute(
                sa.text(
                    "SELECT owner_user_id, authority_epoch, paused_at FROM workflows WHERE artifact_id = :id FOR SHARE"
                ),
                {"id": artifact_id},
            )
            .mappings()
            .first()
        )
        if workflow is None:
            raise ActivationConflict("no such workflow")
        if workflow["paused_at"] is not None:
            raise WorkflowPaused("the workflow is paused")
        if int(workflow["authority_epoch"]) != expected_epoch:
            raise EpochMismatch("the authority epoch moved since the readiness check")
        for pinned in (pins or {}).get("consents") or []:
            still = conn.execute(
                sa.text(
                    "SELECT 1 FROM workflow_consents WHERE id = :id AND revoked_at IS NULL "
                    "AND (expires_at IS NULL OR expires_at > clock_timestamp())"
                ),
                {"id": pinned["consent_id"]},
            ).first()
            if still is None:
                raise ActivationConflict("a consent this version depends on has ended")
        self._borrowed_consents_live(conn, pins)
        for pinned in ((pins or {}).get("borrowed_agents") or {}).values():
            if copy_problem(conn, pinned["agent_id"], pinned["copy_digest"], workflow["owner_user_id"]):
                raise ActivationConflict(
                    "this version uses an agent someone lent, and a lent agent is copied only when a version "
                    "is activated; activate a version that uses it first"
                )
        digest = conn.execute(
            sa.text("SELECT digest FROM workflow_versions WHERE artifact_id = :id AND version_number = :n"),
            {"id": artifact_id, "n": version_number},
        ).scalar()
        if digest is None:
            raise ActivationConflict("no such workflow version")
        if digest != expected_digest:
            raise PayloadConflict("the version's digest differs from the one that was checked")
        snapshot_id = new_id("wfa")
        conn.execute(
            sa.text(
                "INSERT INTO workflow_activations (id, artifact_id, version_number, definition_digest, "
                "owner_user_id, activated_by, authority_epoch, state, pins, execution_snapshot, acknowledgements) "
                "VALUES (:id, :artifact_id, :n, :digest, :owner, :by, :epoch, 'test', CAST(:pins AS jsonb), "
                "CAST(:snapshot AS jsonb), CAST(:disclosure AS jsonb))"
            ),
            {
                "id": snapshot_id,
                "artifact_id": artifact_id,
                "n": version_number,
                "digest": expected_digest,
                "owner": workflow["owner_user_id"],
                "by": started_by,
                "epoch": expected_epoch,
                "pins": json.dumps(pins),
                "snapshot": json.dumps(execution_snapshot),
                "disclosure": json.dumps(disclosure),
            },
        )
        return snapshot_id

    @staticmethod
    def _borrowed_consents_live(conn: Any, pins: dict[str, Any]) -> None:
        for pinned in ((pins or {}).get("borrowed_agents") or {}).values():
            still = conn.execute(
                sa.text(
                    "SELECT 1 FROM workflow_consents WHERE id = :id AND revoked_at IS NULL "
                    "AND (expires_at IS NULL OR expires_at > clock_timestamp())"
                ),
                {"id": pinned["consent_id"]},
            ).first()
            if still is None:
                raise ActivationConflict("the person who lent an agent withdrew the consent or it expired")

    def get(self, activation_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return _row(
                conn.execute(sa.text("SELECT * FROM workflow_activations WHERE id = :id"), {"id": activation_id})
                .mappings()
                .first()
            )

    def get_active(self, artifact_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return _row(
                conn.execute(
                    sa.text("SELECT * FROM workflow_activations WHERE artifact_id = :id AND state = 'active'"),
                    {"id": artifact_id},
                )
                .mappings()
                .first()
            )

    def active_snapshots(self, artifact_ids: list[str]) -> list[dict[str, Any]]:
        if not artifact_ids:
            return []
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT id, artifact_id, execution_snapshot FROM workflow_activations "
                    "WHERE state = 'active' AND artifact_id = ANY(:ids)"
                ),
                {"ids": list(artifact_ids)},
            ).mappings()
            return [dict(r) for r in rows]

    def active_using_agent(self, agent_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT a.id, a.artifact_id, a.version_number, a.owner_user_id, a.execution_snapshot "
                    "FROM workflow_activations a WHERE a.state = 'active' AND EXISTS ("
                    "SELECT 1 FROM jsonb_each(COALESCE(a.execution_snapshot->'agents', CAST('{}' AS jsonb))) e "
                    "WHERE e.value->>'agent_id' = :agent_id) ORDER BY a.activated_at DESC, a.id"
                ),
                {"agent_id": agent_id},
            ).mappings()
            return [dict(r) for r in rows]

    def latest_for_versions(self, artifact_id: str, version_numbers: list[int]) -> dict[int, dict[str, Any]]:
        if not version_numbers:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT DISTINCT ON (version_number) id, version_number, activated_at, activated_by, note, state "
                    "FROM workflow_activations WHERE artifact_id = :id AND version_number = ANY(:numbers) "
                    "AND state <> 'test' ORDER BY version_number, activated_at DESC, id DESC"
                ),
                {"id": artifact_id, "numbers": list(version_numbers)},
            ).mappings()
            return {int(r["version_number"]): dict(r) for r in rows}

    def list_for_artifact(self, artifact_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT * FROM workflow_activations WHERE artifact_id = :id AND state <> 'test' "
                    "ORDER BY activated_at DESC"
                ),
                {"id": artifact_id},
            ).mappings()
            return [dict(r) for r in rows]

    def retire(self, activation_id: str, by_owner: str | None = None, *, instance_admin: bool = False) -> bool:
        with self._engine.begin() as conn:
            artifact_id = conn.execute(
                sa.text("SELECT artifact_id FROM workflow_activations WHERE id = :id"), {"id": activation_id}
            ).scalar()
            if artifact_id is None:
                return False
            lock_workflow(conn, artifact_id)
            conn.execute(
                sa.text("SELECT 1 FROM workflows WHERE artifact_id = :id FOR UPDATE"), {"id": artifact_id}
            ).all()
            if by_owner is not None:
                owner = conn.execute(
                    sa.text("SELECT owner_user_id FROM workflows WHERE artifact_id = :id"), {"id": artifact_id}
                ).scalar()
                if instance_admin:
                    confirm_instance_admin_in(conn, owner, by_owner)
                elif owner != by_owner:
                    raise NotEligible("only the workflow's owner can do this")
            result = conn.execute(
                sa.text(
                    "UPDATE workflow_activations SET state = 'retired', retired_at = CURRENT_TIMESTAMP "
                    "WHERE id = :id AND state = 'active'"
                ),
                {"id": activation_id},
            )
        return bool(result.rowcount)

    def runnable(self, activation_id: str) -> bool:
        with self._engine.connect() as conn:
            return bool(
                conn.execute(
                    sa.text(
                        "SELECT 1 FROM workflow_activations a JOIN workflows w ON w.artifact_id = a.artifact_id "
                        "WHERE a.id = :id AND a.state = 'active' AND w.paused_at IS NULL "
                        "AND w.authority_epoch = a.authority_epoch"
                    ),
                    {"id": activation_id},
                ).first()
            )
