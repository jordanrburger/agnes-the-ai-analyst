"""Computers and their agent assignments (``computers``, ``computer_assignments``) — Postgres-only."""

from __future__ import annotations

import json
import uuid
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

_COLUMNS = (
    "id, owner_user_id, name, kind, status, incus_name, image, cpus, memory_mb, disk_gb, is_default, "
    "access_token_ref, allowed_origins, last_used_at, created_at, updated_at, held_by_user_id, held_at, "
    "hand_request_reason, hand_request_session_id, hand_requested_at, held_profile"
)
_UPDATABLE = frozenset(
    {
        "name",
        "kind",
        "status",
        "image",
        "cpus",
        "memory_mb",
        "disk_gb",
        "is_default",
        "access_token_ref",
        "allowed_origins",
        "last_used_at",
        "held_by_user_id",
        "held_at",
        "held_profile",
        "hand_request_reason",
        "hand_request_session_id",
        "hand_requested_at",
    }
)
_CAPACITY_LOCK = "computers:capacity"
_ASSIGNMENT_COLUMNS = "agent_id, computer_id, assigned_by, created_at"


def _iso(value: Any) -> str | None:
    return value.isoformat() if value is not None else None


def _row(r: Any) -> dict[str, Any]:
    m = dict(r._mapping)
    for key in ("last_used_at", "created_at", "updated_at", "held_at", "hand_requested_at"):
        m[key] = _iso(m[key])
    if isinstance(m["allowed_origins"], str):
        m["allowed_origins"] = json.loads(m["allowed_origins"])
    return m


def _assignment_row(r: Any) -> dict[str, Any]:
    m = dict(r._mapping)
    m["created_at"] = _iso(m["created_at"])
    return m


class ComputersPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def create(
        self,
        owner_user_id: str,
        name: str,
        kind: str,
        image: str,
        cpus: int | None,
        memory_mb: int | None,
        disk_gb: int | None,
        is_default: bool,
    ) -> dict[str, Any]:
        computer_id = uuid.uuid4().hex
        with self._engine.begin() as conn:
            r = conn.execute(
                sa.text(
                    "INSERT INTO computers (id, owner_user_id, name, kind, incus_name, image, cpus, memory_mb, "
                    "disk_gb, is_default) VALUES (:id, :owner, :name, :kind, :incus, :image, :cpus, :mem, :disk, "
                    f":dflt) RETURNING {_COLUMNS}"
                ),
                {
                    "id": computer_id,
                    "owner": owner_user_id,
                    "name": name,
                    "kind": kind,
                    "incus": f"agnes-c-{computer_id[:12]}",
                    "image": image,
                    "cpus": cpus,
                    "mem": memory_mb,
                    "disk": disk_gb,
                    "dflt": is_default,
                },
            ).one()
        return _row(r)

    def get(self, computer_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            r = conn.execute(sa.text(f"SELECT {_COLUMNS} FROM computers WHERE id = :i"), {"i": computer_id}).first()
        return _row(r) if r is not None else None

    def get_default(self, owner_user_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            r = conn.execute(
                sa.text(f"SELECT {_COLUMNS} FROM computers WHERE owner_user_id = :o AND is_default"),
                {"o": owner_user_id},
            ).first()
        return _row(r) if r is not None else None

    def list_for_owner(self, owner_user_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(f"SELECT {_COLUMNS} FROM computers WHERE owner_user_id = :o ORDER BY created_at, id"),
                {"o": owner_user_id},
            ).all()
        return [_row(r) for r in rows]

    def list_all(self) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(f"SELECT {_COLUMNS} FROM computers ORDER BY created_at, id")).all()
        return [_row(r) for r in rows]

    def update(self, computer_id: str, **fields: Any) -> dict[str, Any]:
        unknown = set(fields) - _UPDATABLE
        if unknown:
            raise ValueError(f"unknown computer fields: {sorted(unknown)}")
        params: dict[str, Any] = {"i": computer_id}
        sets = ["updated_at = now()"]
        for key, value in fields.items():
            if key == "allowed_origins":
                sets.append("allowed_origins = CAST(:allowed_origins AS jsonb)")
                params[key] = json.dumps(value)
            else:
                sets.append(f"{key} = :{key}")
                params[key] = value
        with self._engine.begin() as conn:
            r = conn.execute(
                sa.text(f"UPDATE computers SET {', '.join(sets)} WHERE id = :i RETURNING {_COLUMNS}"), params
            ).first()
        if r is None:
            raise KeyError(computer_id)
        return _row(r)

    def admit_start(self, computer_id: str, max_running: int) -> dict[str, Any] | None:
        with self._engine.begin() as conn:
            conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": _CAPACITY_LOCK})
            holding = conn.execute(
                sa.text("SELECT count(*) FROM computers WHERE status IN ('starting', 'running') AND id <> :i"),
                {"i": computer_id},
            ).scalar_one()
            if holding >= max_running:
                return None
            r = conn.execute(
                sa.text(
                    f"UPDATE computers SET status = 'starting', updated_at = now() WHERE id = :i RETURNING {_COLUMNS}"
                ),
                {"i": computer_id},
            ).first()
        if r is None:
            raise KeyError(computer_id)
        return _row(r)

    def any_started(self) -> bool:
        with self._engine.connect() as conn:
            r = conn.execute(
                sa.text("SELECT 1 FROM computers WHERE last_used_at IS NOT NULL OR status = 'running' LIMIT 1")
            ).first()
        return r is not None

    def touch(self, computer_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE computers SET last_used_at = now(), updated_at = now() WHERE id = :i"),
                {"i": computer_id},
            )

    def delete(self, computer_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(sa.text("DELETE FROM computers WHERE id = :i"), {"i": computer_id})

    def assign(self, agent_id: str, computer_id: str, assigned_by: str | None) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO computer_assignments (agent_id, computer_id, assigned_by) VALUES (:a, :c, :b) "
                    "ON CONFLICT (agent_id) DO UPDATE SET computer_id = EXCLUDED.computer_id, "
                    "assigned_by = EXCLUDED.assigned_by, created_at = now()"
                ),
                {"a": agent_id, "c": computer_id, "b": assigned_by},
            )

    def unassign(self, agent_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(sa.text("DELETE FROM computer_assignments WHERE agent_id = :a"), {"a": agent_id})

    def assignment(self, agent_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            r = conn.execute(
                sa.text(f"SELECT {_ASSIGNMENT_COLUMNS} FROM computer_assignments WHERE agent_id = :a"),
                {"a": agent_id},
            ).first()
        return _assignment_row(r) if r is not None else None

    def assignments_for(self, computer_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"SELECT {_ASSIGNMENT_COLUMNS} FROM computer_assignments WHERE computer_id = :c "
                    "ORDER BY created_at, agent_id"
                ),
                {"c": computer_id},
            ).all()
        return [_assignment_row(r) for r in rows]

    def hand_waiting_sessions(self, seconds: float) -> set[str]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT hand_request_session_id FROM computers "
                    "WHERE hand_request_session_id IS NOT NULL AND hand_requested_at IS NOT NULL "
                    "AND GREATEST(hand_requested_at, COALESCE(held_at, hand_requested_at)) "
                    "> now() - make_interval(secs => :s)"
                ),
                {"s": float(seconds)},
            ).all()
        return {str(r[0]) for r in rows}

    def idle_since(self, minutes: int) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"SELECT {_COLUMNS} FROM computers WHERE status = 'running' "
                    "AND COALESCE(last_used_at, created_at) < now() - make_interval(mins => :m) "
                    "ORDER BY COALESCE(last_used_at, created_at), id"
                ),
                {"m": minutes},
            ).all()
        return [_row(r) for r in rows]
