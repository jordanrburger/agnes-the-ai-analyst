from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError

from src.artifacts.ids import prefixed

RESERVED_STATUSES = ("running", "succeeded", "unknown")
FINAL_STATUSES = ("succeeded", "failed", "unknown", "cancelled", "expired")


def _now() -> datetime:
    return datetime.now(UTC)


class ReportActionRunsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    def get(self, run_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text("SELECT * FROM report_action_runs WHERE id = :id"), {"id": run_id})
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def get_by_session(self, session_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM report_action_runs WHERE session_id = :sid ORDER BY created_at DESC LIMIT 1"
                    ),
                    {"sid": session_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def find_reserved(
        self, artifact_id: str, version_number: int, action_id: str, scope_key: str
    ) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM report_action_runs WHERE artifact_id = :a AND version_number = :v "
                        "AND action_id = :act AND scope_key = :k AND status = ANY(:st)"
                    ),
                    {
                        "a": artifact_id,
                        "v": version_number,
                        "act": action_id,
                        "k": scope_key,
                        "st": list(RESERVED_STATUSES),
                    },
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def upsert_prepared(
        self,
        *,
        artifact_id: str,
        version_number: int,
        action_id: str,
        actions_hash: str,
        agent_id: str,
        template_fingerprint: str,
        reader_user_id: str,
        scope_mode: str,
        scope_key: str,
        frozen_payload: dict[str, Any],
        payload_hash: str,
        ttl_seconds: int,
    ) -> dict[str, Any]:
        now = _now()
        params = {
            "id": prefixed("arn"),
            "a": artifact_id,
            "v": version_number,
            "act": action_id,
            "ah": actions_hash,
            "ag": agent_id,
            "fp": template_fingerprint,
            "r": reader_user_id,
            "sm": scope_mode,
            "sk": scope_key,
            "fz": json.dumps(frozen_payload, separators=(",", ":"), default=str),
            "ph": payload_hash,
            "exp": now + timedelta(seconds=ttl_seconds),
            "now": now,
        }
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE report_action_runs SET status = 'expired', finished_at = :now, updated_at = :now "
                    "WHERE artifact_id = :a AND version_number = :v AND action_id = :act "
                    "AND reader_user_id = :r AND status = 'prepared' AND prepared_expires_at <= :now"
                ),
                params,
            )
            row = (
                conn.execute(
                    sa.text(
                        "INSERT INTO report_action_runs (id, artifact_id, version_number, action_id, actions_hash, "
                        "agent_id, template_fingerprint, reader_user_id, scope_mode, scope_key, frozen_payload, "
                        "payload_hash, status, prepared_expires_at, created_at, updated_at) "
                        "VALUES (:id, :a, :v, :act, :ah, :ag, :fp, :r, :sm, :sk, CAST(:fz AS JSONB), :ph, "
                        "'prepared', :exp, :now, :now) "
                        "ON CONFLICT (artifact_id, version_number, action_id, reader_user_id) "
                        "WHERE status = 'prepared' DO UPDATE SET actions_hash = EXCLUDED.actions_hash, "
                        "agent_id = EXCLUDED.agent_id, template_fingerprint = EXCLUDED.template_fingerprint, "
                        "scope_mode = EXCLUDED.scope_mode, scope_key = EXCLUDED.scope_key, "
                        "frozen_payload = EXCLUDED.frozen_payload, payload_hash = EXCLUDED.payload_hash, "
                        "prepared_expires_at = EXCLUDED.prepared_expires_at, updated_at = EXCLUDED.updated_at "
                        "RETURNING *"
                    ),
                    params,
                )
                .mappings()
                .one()
            )
        return dict(row)

    def reserve(self, run_id: str, reader_user_id: str) -> tuple[str, dict[str, Any] | None]:
        now = _now()
        try:
            with self._engine.begin() as conn:
                row = (
                    conn.execute(
                        sa.text(
                            "UPDATE report_action_runs SET status = 'running', confirmed_at = :now, updated_at = :now "
                            "WHERE id = :id AND reader_user_id = :r AND status = 'prepared' "
                            "AND prepared_expires_at > :now RETURNING *"
                        ),
                        {"id": run_id, "r": reader_user_id, "now": now},
                    )
                    .mappings()
                    .first()
                )
        except IntegrityError:
            return "conflict", None
        if row is None:
            return "not_prepared", None
        return "reserved", dict(row)

    def bind_session(self, run_id: str, session_id: str) -> dict[str, Any] | None:
        return self._update(run_id, ("running",), sets={"session_id": session_id}, only_if_null="session_id")

    def finish(
        self,
        run_id: str,
        to_status: str,
        *,
        from_statuses: tuple[str, ...],
        external_link: str | None = None,
        error_code: str | None = None,
    ) -> dict[str, Any] | None:
        sets: dict[str, Any] = {"status": to_status, "finished_at": _now()}
        if external_link is not None:
            sets["external_link"] = external_link
        if error_code is not None:
            sets["error_code"] = error_code
        return self._update(run_id, from_statuses, sets=sets)

    def mark_unknown_if_stale(self, run_id: str, older_than_seconds: int) -> dict[str, Any] | None:
        cutoff = _now() - timedelta(seconds=older_than_seconds)
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "UPDATE report_action_runs SET status = 'unknown', finished_at = :now, updated_at = :now "
                        "WHERE id = :id AND status = 'running' AND confirmed_at < :cutoff RETURNING *"
                    ),
                    {"id": run_id, "cutoff": cutoff, "now": _now()},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def _update(
        self,
        run_id: str,
        from_statuses: tuple[str, ...],
        *,
        sets: dict[str, Any],
        only_if_null: str | None = None,
    ) -> dict[str, Any] | None:
        columns = ", ".join(f"{name} = :v_{name}" for name in sets)
        params: dict[str, Any] = {f"v_{name}": value for name, value in sets.items()}
        params.update({"id": run_id, "st": list(from_statuses), "now": _now()})
        guard = f" AND {only_if_null} IS NULL" if only_if_null else ""
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        f"UPDATE report_action_runs SET {columns}, updated_at = :now "
                        f"WHERE id = :id AND status = ANY(:st){guard} RETURNING *"
                    ),
                    params,
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None
