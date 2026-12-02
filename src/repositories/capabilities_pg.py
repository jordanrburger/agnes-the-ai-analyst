from __future__ import annotations

import uuid
from collections.abc import Iterable
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError

from src.repository_errors import CapabilityNameTaken

ACTIVE_STATES = ("proposed", "declared", "confirmed", "stale")
LISTED_STATES = ("declared", "confirmed", "stale")
_FIELDS = (
    "holder_kind",
    "holder_id",
    "name",
    "description",
    "topic_id",
    "state",
    "confirmed_by_holder_at",
    "last_evidence_at",
    "proposal_evidence_count",
    "created_by_user_id",
)
_UPDATABLE = frozenset(
    {
        "name",
        "description",
        "topic_id",
        "state",
        "confirmed_by_holder_at",
        "last_evidence_at",
        "proposal_evidence_count",
    }
)
_UNIQUE = "ux_capabilities_active_name"


def _name_taken(exc: IntegrityError) -> bool:
    return _UNIQUE in str(exc.orig)


class CapabilitiesPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def create(self, row: dict[str, Any]) -> dict[str, Any]:
        values = {field: row.get(field) for field in _FIELDS}
        values["id"] = row.get("id") or f"cap_{uuid.uuid4().hex[:16]}"
        values["state"] = values["state"] or "declared"
        values["proposal_evidence_count"] = int(values["proposal_evidence_count"] or 0)
        columns = ("id", *_FIELDS)
        try:
            with self._engine.begin() as conn:
                created = (
                    conn.execute(
                        sa.text(
                            f"INSERT INTO capabilities ({', '.join(columns)}) "
                            f"VALUES ({', '.join(':' + c for c in columns)}) RETURNING *"
                        ),
                        values,
                    )
                    .mappings()
                    .one()
                )
        except IntegrityError as exc:
            if _name_taken(exc):
                raise CapabilityNameTaken(str(values["name"] or "")) from exc
            raise
        return dict(created)

    def get(self, capability_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text("SELECT * FROM capabilities WHERE id = :id"), {"id": capability_id})
                .mappings()
                .first()
            )
        return dict(row) if row is not None else None

    def for_holders(
        self, holders: Iterable[tuple[str, str]], states: tuple[str, ...]
    ) -> dict[tuple[str, str], list[dict[str, Any]]]:
        pairs = sorted({(k, h) for k, h in holders if k and h})
        if not pairs or not states:
            return {}
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT c.* FROM capabilities c "
                        "JOIN unnest(CAST(:kinds AS text[]), CAST(:ids AS text[])) AS h(kind, id) "
                        "ON c.holder_kind = h.kind AND c.holder_id = h.id "
                        "WHERE c.state = ANY(:states) ORDER BY lower(c.name), c.id"
                    ),
                    {"kinds": [k for k, _ in pairs], "ids": [h for _, h in pairs], "states": list(states)},
                )
                .mappings()
                .all()
            )
        out: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for r in rows:
            out.setdefault((r["holder_kind"], r["holder_id"]), []).append(dict(r))
        return out

    def active_rows(self) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text("SELECT * FROM capabilities WHERE state = ANY(:states) ORDER BY lower(name), id"),
                    {"states": list(LISTED_STATES)},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def update(self, capability_id: str, *, expect_states: tuple[str, ...], **fields: Any) -> dict[str, Any] | None:
        unknown = set(fields) - _UPDATABLE
        if unknown:
            raise ValueError(f"not updatable: {sorted(unknown)}")
        assignments = [f"{name} = :{name}" for name in sorted(fields)]
        assignments.append("updated_at = now()")
        params: dict[str, Any] = {**fields, "id": capability_id, "expect": list(expect_states)}
        try:
            with self._engine.begin() as conn:
                row = (
                    conn.execute(
                        sa.text(
                            f"UPDATE capabilities SET {', '.join(assignments)} "
                            "WHERE id = :id AND state = ANY(:expect) RETURNING *"
                        ),
                        params,
                    )
                    .mappings()
                    .first()
                )
        except IntegrityError as exc:
            if _name_taken(exc):
                raise CapabilityNameTaken(str(fields.get("name") or "")) from exc
            raise
        return dict(row) if row is not None else None

    def count_active(self, holder_kind: str, holder_id: str) -> int:
        with self._engine.connect() as conn:
            return int(
                conn.execute(
                    sa.text(
                        "SELECT count(*) FROM capabilities "
                        "WHERE holder_kind = :k AND holder_id = :h AND state = ANY(:states)"
                    ),
                    {"k": holder_kind, "h": holder_id, "states": list(ACTIVE_STATES)},
                ).scalar_one()
            )

    def holders_with_holder_confirmation(self) -> list[tuple[str, str]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT DISTINCT holder_kind, holder_id FROM capabilities "
                    "WHERE state = ANY(:states) ORDER BY holder_kind, holder_id"
                ),
                {"states": list(LISTED_STATES)},
            ).all()
        return [(r[0], r[1]) for r in rows]
