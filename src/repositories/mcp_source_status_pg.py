from __future__ import annotations

from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

_OBSERVATION_COLUMNS = (
    "observations_reset_at",
    "last_checked_at",
    "last_outcome",
    "last_ok_at",
    "last_error_at",
    "last_error_phase",
    "last_error_class",
    "last_error_http_status",
    "last_error_message",
)

_NEWER_CHECK = "(t.last_checked_at IS NULL OR EXCLUDED.last_checked_at >= t.last_checked_at)"
_NEWER_ERROR = (
    "(EXCLUDED.last_error_at IS NOT NULL AND (t.last_error_at IS NULL OR EXCLUDED.last_error_at >= t.last_error_at))"
)

_RECORD_OBSERVATION = (
    "INSERT INTO mcp_source_status AS t (source_id, config_fingerprint, last_checked_at, last_outcome, "
    "last_ok_at, last_error_at, last_error_phase, last_error_class, last_error_http_status, last_error_message) "
    "VALUES (:s, :fp, :at, :outcome, :ok_at, :err_at, :phase, :cls, :status, :msg) "
    "ON CONFLICT (source_id) DO UPDATE SET "
    "config_fingerprint = COALESCE(t.config_fingerprint, EXCLUDED.config_fingerprint), "
    f"last_checked_at = CASE WHEN {_NEWER_CHECK} THEN EXCLUDED.last_checked_at ELSE t.last_checked_at END, "
    f"last_outcome = CASE WHEN {_NEWER_CHECK} THEN EXCLUDED.last_outcome ELSE t.last_outcome END, "
    "last_ok_at = GREATEST(t.last_ok_at, EXCLUDED.last_ok_at), "
    f"last_error_at = CASE WHEN {_NEWER_ERROR} THEN EXCLUDED.last_error_at ELSE t.last_error_at END, "
    f"last_error_phase = CASE WHEN {_NEWER_ERROR} THEN EXCLUDED.last_error_phase ELSE t.last_error_phase END, "
    f"last_error_class = CASE WHEN {_NEWER_ERROR} THEN EXCLUDED.last_error_class ELSE t.last_error_class END, "
    f"last_error_http_status = CASE WHEN {_NEWER_ERROR} THEN EXCLUDED.last_error_http_status "
    "ELSE t.last_error_http_status END, "
    f"last_error_message = CASE WHEN {_NEWER_ERROR} THEN EXCLUDED.last_error_message ELSE t.last_error_message END "
    "WHERE CAST(:started AS TIMESTAMPTZ) IS NULL OR t.observations_reset_at IS NULL "
    "OR CAST(:started AS TIMESTAMPTZ) >= t.observations_reset_at"
)

_SELECT = (
    "SELECT t.source_id, t.created_by_kind, t.created_by_id, t.funded_by_user_id, t.config_fingerprint, "
    "t.last_checked_at, t.last_outcome, t.last_ok_at, t.last_error_at, t.last_error_phase, t.last_error_class, "
    "t.last_error_http_status, t.last_error_message, "
    "CASE WHEN t.created_by_kind = 'user' THEN cu.email WHEN t.created_by_kind = 'agent' THEN ca.name END, "
    "fu.email "
    "FROM mcp_source_status t "
    "LEFT JOIN users cu ON t.created_by_kind = 'user' AND cu.id = t.created_by_id "
    "LEFT JOIN agents ca ON t.created_by_kind = 'agent' AND ca.id = t.created_by_id "
    "LEFT JOIN users fu ON fu.id = t.funded_by_user_id "
    "WHERE t.source_id IN :ids"
)


def _bound(conn: Connection, timeout_ms: int | None) -> None:
    if timeout_ms:
        conn.execute(sa.text("SELECT set_config('statement_timeout', :v, true)"), {"v": f"{int(timeout_ms)}ms"})


class MCPSourceStatusPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    def record_creator(
        self,
        source_id: str,
        kind: str,
        creator_id: str,
        funded_by: str | None = None,
        *,
        timeout_ms: int | None = None,
    ) -> None:
        with self._engine.begin() as conn:
            _bound(conn, timeout_ms)
            conn.execute(
                sa.text(
                    "INSERT INTO mcp_source_status AS t (source_id, created_by_kind, created_by_id, funded_by_user_id) "
                    "VALUES (:s, :k, :c, :f) ON CONFLICT (source_id) DO UPDATE SET "
                    "created_by_kind = COALESCE(t.created_by_kind, EXCLUDED.created_by_kind), "
                    "created_by_id = CASE WHEN t.created_by_kind IS NULL THEN EXCLUDED.created_by_id "
                    "ELSE t.created_by_id END, "
                    "funded_by_user_id = CASE WHEN t.created_by_kind IS NULL THEN EXCLUDED.funded_by_user_id "
                    "ELSE t.funded_by_user_id END"
                ),
                {"s": source_id, "k": kind, "c": creator_id, "f": funded_by},
            )

    def record_observation(
        self,
        source_id: str,
        fingerprint: str | None,
        observed_at: datetime,
        outcome: str,
        diag: dict[str, Any] | None = None,
        *,
        started_at: datetime | None = None,
        timeout_ms: int | None = None,
    ) -> None:
        failed = diag is not None
        diag = diag or {}
        with self._engine.begin() as conn:
            _bound(conn, timeout_ms)
            conn.execute(
                sa.text(_RECORD_OBSERVATION),
                {
                    "s": source_id,
                    "fp": fingerprint,
                    "at": observed_at,
                    "outcome": outcome,
                    "ok_at": None if failed else observed_at,
                    "err_at": observed_at if failed else None,
                    "phase": diag.get("phase") if failed else None,
                    "cls": diag.get("error_class") if failed else None,
                    "status": diag.get("http_status") if failed else None,
                    "msg": diag.get("message") if failed else None,
                    "started": started_at,
                },
            )

    def reset_observations(self, source_id: str, fingerprint: str | None, reset_at: datetime) -> None:
        cleared = ", ".join(f"{c} = NULL" for c in _OBSERVATION_COLUMNS if c != "observations_reset_at")
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO mcp_source_status AS t (source_id, config_fingerprint, observations_reset_at) "
                    "VALUES (:s, :fp, :at) ON CONFLICT (source_id) DO UPDATE SET "
                    f"config_fingerprint = EXCLUDED.config_fingerprint, "
                    f"observations_reset_at = EXCLUDED.observations_reset_at, {cleared}"
                ),
                {"s": source_id, "fp": fingerprint, "at": reset_at},
            )

    def get_many(self, source_ids: list[str], *, timeout_ms: int | None = None) -> dict[str, dict[str, Any]]:
        ids = [i for i in dict.fromkeys(source_ids) if i]
        if not ids:
            return {}
        stmt = sa.text(_SELECT).bindparams(sa.bindparam("ids", expanding=True))
        with self._engine.begin() as conn:
            _bound(conn, timeout_ms)
            rows = conn.execute(stmt, {"ids": ids}).all()
        return {row[0]: _to_dict(row) for row in rows}


def _to_dict(row: Any) -> dict[str, Any]:
    return {
        "source_id": row[0],
        "created_by_kind": row[1],
        "created_by_id": row[2],
        "funded_by_user_id": row[3],
        "config_fingerprint": row[4],
        "last_checked_at": row[5],
        "last_outcome": row[6],
        "last_ok_at": row[7],
        "last_error_at": row[8],
        "last_error_phase": row[9],
        "last_error_class": row[10],
        "last_error_http_status": row[11],
        "last_error_message": row[12],
        "created_by_display": row[13],
        "funded_by_display": row[14],
    }
