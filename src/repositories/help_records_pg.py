from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.repository_errors import HelpRateLimited

_FIELDS = ("id", "helper_user_id", "helped_user_id", "agent_id", "session_id", "run_id", "what", "ref", "capability_id")
_ROLES = {"helper": "helper_user_id = :u", "helped": "helped_user_id = :u"}


class HelpRecordsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def helped_counts(self, helper_ids: list[str], since: datetime) -> dict[str, int]:
        ids = sorted({h for h in helper_ids if h})
        if not ids:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT helper_user_id, count(DISTINCT helped_user_id) AS helped FROM help_records "
                    "WHERE helper_user_id = ANY(:ids) AND state = 'confirmed' AND recorded_at >= :since "
                    "GROUP BY helper_user_id"
                ),
                {"ids": ids, "since": since},
            ).all()
        return {r[0]: int(r[1]) for r in rows}

    def record(self, row: dict[str, Any], *, since: datetime, per_hour: int, per_session: int) -> dict[str, Any]:
        values = {field: row.get(field) for field in _FIELDS}
        values["id"] = values["id"] or uuid.uuid4().hex
        helped = values["helped_user_id"]
        session_id = values["session_id"]
        with self._engine.begin() as conn:
            conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"help:{helped}"})
            hourly = conn.execute(
                sa.text("SELECT count(*) FROM help_records WHERE helped_user_id = :u AND recorded_at >= :since"),
                {"u": helped, "since": since},
            ).scalar_one()
            if hourly >= per_hour:
                raise HelpRateLimited("hour")
            if session_id:
                in_session = conn.execute(
                    sa.text("SELECT count(*) FROM help_records WHERE session_id = :s"),
                    {"s": session_id},
                ).scalar_one()
                if in_session >= per_session:
                    raise HelpRateLimited("session")
            inserted = (
                conn.execute(
                    sa.text(
                        "INSERT INTO help_records (id, helper_user_id, helped_user_id, agent_id, session_id, run_id, "
                        "what, ref, capability_id) VALUES (:id, :helper_user_id, :helped_user_id, :agent_id, :session_id, "
                        ":run_id, :what, :ref, :capability_id) RETURNING *"
                    ),
                    values,
                )
                .mappings()
                .one()
            )
        return dict(inserted)

    def get(self, record_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            found = (
                conn.execute(sa.text("SELECT * FROM help_records WHERE id = :id"), {"id": record_id}).mappings().first()
            )
        return dict(found) if found else None

    def list_for(
        self, user_id: str, *, as_: str, state: str | None, limit: int, offset: int, record_id: str | None = None
    ) -> tuple[list[dict[str, Any]], int]:
        where = [_ROLES.get(as_, "(helper_user_id = :u OR helped_user_id = :u)")]
        params: dict[str, Any] = {"u": user_id, "limit": limit, "offset": offset}
        if state:
            where.append("state = :state")
            params["state"] = state
        if record_id:
            where.append("id = :record_id")
            params["record_id"] = record_id
        clause = " AND ".join(where)
        with self._engine.connect() as conn:
            total = conn.execute(sa.text(f"SELECT count(*) FROM help_records WHERE {clause}"), params).scalar_one()
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT * FROM help_records WHERE {clause} "
                        "ORDER BY recorded_at DESC, id DESC LIMIT :limit OFFSET :offset"
                    ),
                    params,
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows], int(total)

    def decide(self, record_id: str, *, state: str, expect: tuple[str, ...]) -> dict[str, Any] | None:
        with self._engine.begin() as conn:
            updated = (
                conn.execute(
                    sa.text(
                        "UPDATE help_records SET state = :s, decided_at = now() "
                        "WHERE id = :id AND state = ANY(:expect) RETURNING *"
                    ),
                    {"s": state, "id": record_id, "expect": list(expect)},
                )
                .mappings()
                .first()
            )
        return dict(updated) if updated else None

    def confirmed_for(
        self, holder_kind: str, holder_id: str, since: datetime, *, unlinked: bool = False
    ) -> list[dict[str, Any]]:
        column = "agent_id" if holder_kind == "agent" else "helper_user_id"
        linked = " AND capability_id IS NULL" if unlinked else ""
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT id, agent_id, helper_user_id, helped_user_id, session_id, capability_id, "
                        "recorded_at, decided_at FROM help_records "
                        f"WHERE {column} = :h AND state = 'confirmed' AND recorded_at >= :since{linked} "
                        "ORDER BY recorded_at DESC, id"
                    ),
                    {"h": holder_id, "since": since},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def unlinked_confirmed_holders(self, since: datetime) -> list[tuple[str, str]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT DISTINCT helper_user_id FROM help_records "
                    "WHERE state = 'confirmed' AND capability_id IS NULL AND recorded_at >= :since "
                    "ORDER BY helper_user_id"
                ),
                {"since": since},
            ).all()
        return [("person", r[0]) for r in rows]

    def set_capability(self, record_id: str, capability_id: str) -> dict[str, Any] | None:
        with self._engine.begin() as conn:
            updated = (
                conn.execute(
                    sa.text("UPDATE help_records SET capability_id = :c WHERE id = :id RETURNING *"),
                    {"c": capability_id, "id": record_id},
                )
                .mappings()
                .first()
            )
        return dict(updated) if updated else None
