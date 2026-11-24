from __future__ import annotations

import json
import secrets
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

OPEN_STATUSES = ("pending", "opened")
DECISION_STATUSES = ("approved", "declined")
UPDATABLE = ("status", "receiver_request_id", "status_url", "decision_note")


class PackageAccessRequestsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def create(
        self,
        *,
        package_id: str,
        requested_by: str,
        tables: list[str],
        reason: str | None,
        destination: str,
        status: str,
    ) -> dict[str, Any]:
        request_id = "pkgreq_" + secrets.token_hex(8)
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        """INSERT INTO package_access_requests
                           (id, package_id, requested_by, tables, reason, destination, status)
                           VALUES (:id, :package_id, :requested_by, CAST(:tables AS jsonb), :reason,
                                   :destination, :status)
                           RETURNING *"""
                    ),
                    {
                        "id": request_id,
                        "package_id": package_id,
                        "requested_by": requested_by,
                        "tables": json.dumps(tables),
                        "reason": reason,
                        "destination": destination,
                        "status": status,
                    },
                )
                .mappings()
                .one()
            )
        return dict(row)

    def get(self, request_id: str) -> dict[str, Any] | None:
        return self._one("SELECT * FROM package_access_requests WHERE id = :id", {"id": request_id})

    def get_by_receiver_id(self, receiver_request_id: str) -> dict[str, Any] | None:
        return self._one(
            """SELECT * FROM package_access_requests WHERE receiver_request_id = :rid
               ORDER BY requested_at DESC LIMIT 1""",
            {"rid": receiver_request_id},
        )

    def list_for_reader(self, package_id: str, requested_by: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        """SELECT * FROM package_access_requests
                           WHERE package_id = :package_id AND requested_by = :requested_by
                           ORDER BY requested_at DESC"""
                    ),
                    {"package_id": package_id, "requested_by": requested_by},
                )
                .mappings()
                .all()
            )
        return [dict(row) for row in rows]

    def update(self, request_id: str, **fields: Any) -> dict[str, Any] | None:
        unknown = set(fields) - set(UPDATABLE)
        if unknown:
            raise ValueError(f"cannot update {sorted(unknown)}")
        if not fields:
            return self.get(request_id)
        assignments = ", ".join(f"{name} = :{name}" for name in fields)
        return self._one(
            f"UPDATE package_access_requests SET {assignments} WHERE id = :id RETURNING *",
            {**fields, "id": request_id},
        )

    def close(self, request_id: str, *, status: str, note: str | None) -> dict[str, Any] | None:
        if status not in DECISION_STATUSES:
            raise ValueError(f"invalid decision {status!r}")
        return self._one(
            """UPDATE package_access_requests
               SET status = :status, decision_note = :note, decided_at = now()
               WHERE id = :id AND status IN ('pending', 'opened')
               RETURNING *""",
            {"id": request_id, "status": status, "note": note},
        )

    def clear(self, request_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """UPDATE package_access_requests SET status = 'cleared', decided_at = COALESCE(decided_at, now())
                       WHERE id = :id AND status <> 'cleared'"""
                ),
                {"id": request_id},
            )

    def _one(self, sql: str, params: dict[str, Any]) -> dict[str, Any] | None:
        with self._engine.begin() as conn:
            row = conn.execute(sa.text(sql), params).mappings().first()
        return dict(row) if row else None
