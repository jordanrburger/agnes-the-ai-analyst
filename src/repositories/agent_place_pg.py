from __future__ import annotations

import json
from collections.abc import Iterable
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

_MAX_DEPTH = 64

ORPHAN_SOURCE = "agents a JOIN users u ON u.id = a.owner_user_id"
BUILT_AGENT_PREDICATE = (
    "a.deleted_at IS NULL AND NOT a.is_default AND a.status IS DISTINCT FROM 'scratch' "
    "AND NOT EXISTS (SELECT 1 FROM personal_agents pa WHERE pa.agent_id = a.id)"
)
ORPHAN_PREDICATE = f"u.deactivated_at IS NOT NULL AND {BUILT_AGENT_PREDICATE}"


def _path(value: Any) -> list[str] | None:
    if isinstance(value, str):
        value = json.loads(value)
    if isinstance(value, list) and value:
        return [str(part) for part in value]
    return None


def _ids(agent_ids: Iterable[str]) -> list[str]:
    return sorted({a for a in agent_ids if a})


def detach_on(conn: Connection, agent_id: str) -> dict[str, Any]:
    parent = (
        conn.execute(
            sa.text(
                "SELECT p.id, p.name FROM agents a JOIN agents p ON p.id = a.parent_agent_id "
                "WHERE a.id = :a FOR UPDATE OF a"
            ),
            {"a": agent_id},
        )
        .mappings()
        .first()
    )
    children = (
        conn.execute(
            sa.text(
                "UPDATE agents SET parent_agent_id = NULL, updated_at = now() "
                "WHERE parent_agent_id = :a AND deleted_at IS NULL AND id <> :a RETURNING id, name"
            ),
            {"a": agent_id},
        )
        .mappings()
        .all()
    )
    if parent is not None:
        conn.execute(
            sa.text("UPDATE agents SET parent_agent_id = NULL, updated_at = now() WHERE id = :a"), {"a": agent_id}
        )
    return {
        "parent": {"id": parent["id"], "name": parent["name"] or ""} if parent is not None else None,
        "children": sorted(
            ({"id": r["id"], "name": r["name"] or ""} for r in children),
            key=lambda c: (c["name"].lower(), c["id"]),
        ),
    }


def _places_on(conn: Connection, agent_ids: list[str]) -> dict[str, dict[str, Any]]:
    places: dict[str, dict[str, Any]] = {}
    asked: set[str] = set()
    wanted = _ids(agent_ids)
    for _ in range(_MAX_DEPTH):
        if not wanted:
            break
        asked.update(wanted)
        rows = (
            conn.execute(
                sa.text("SELECT id, parent_agent_id, unit_path FROM agents WHERE id = ANY(:ids)"), {"ids": wanted}
            )
            .mappings()
            .all()
        )
        for r in rows:
            places[r["id"]] = {"parent_agent_id": r["parent_agent_id"], "unit_path": _path(r["unit_path"])}
        wanted = _ids(p["parent_agent_id"] for p in places.values() if p["parent_agent_id"] not in asked)
    return places


def _inherited_units_on(conn: Connection, agent_id: str) -> dict[str, list[str]]:
    from src.people.place import inherited_unit

    children = [
        r[0]
        for r in conn.execute(
            sa.text("SELECT id FROM agents WHERE parent_agent_id = :a AND deleted_at IS NULL AND id <> :a"),
            {"a": agent_id},
        ).all()
    ]
    if not children:
        return {}
    places = _places_on(conn, children)
    return {child: path for child in children if (path := inherited_unit(child, places))}


def _ancestors_on(conn: Connection, agent_id: str) -> list[str]:
    rows = conn.execute(
        sa.text(
            """WITH RECURSIVE chain(id, depth, seen) AS (
                 SELECT a.parent_agent_id, 1, ARRAY[a.id::text]
                 FROM agents a WHERE a.id = :a AND a.parent_agent_id IS NOT NULL
                 UNION ALL
                 SELECT p.parent_agent_id, c.depth + 1, c.seen || p.id::text
                 FROM chain c JOIN agents p ON p.id = c.id
                 WHERE p.parent_agent_id IS NOT NULL
                   AND NOT (p.id::text = ANY(c.seen))
                   AND c.depth < :max_depth
               )
               SELECT id FROM chain ORDER BY depth"""
        ),
        {"a": agent_id, "max_depth": _MAX_DEPTH},
    ).all()
    out: list[str] = []
    for (value,) in rows:
        if value in out:
            break
        out.append(value)
    return out


class AgentPlacePgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def places(self, agent_ids: Iterable[str]) -> dict[str, dict[str, Any]]:
        ids = _ids(agent_ids)
        if not ids:
            return {}
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text("SELECT id, parent_agent_id, unit_path FROM agents WHERE id = ANY(:ids)"), {"ids": ids}
                )
                .mappings()
                .all()
            )
        return {r["id"]: {"parent_agent_id": r["parent_agent_id"], "unit_path": _path(r["unit_path"])} for r in rows}

    def children_of(self, agent_ids: Iterable[str]) -> dict[str, list[dict[str, Any]]]:
        ids = _ids(agent_ids)
        if not ids:
            return {}
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT parent_agent_id, id, name, owner_user_id, status FROM agents "
                        "WHERE parent_agent_id = ANY(:ids) AND deleted_at IS NULL ORDER BY lower(name), id"
                    ),
                    {"ids": ids},
                )
                .mappings()
                .all()
            )
        children: dict[str, list[dict[str, Any]]] = {}
        for r in rows:
            children.setdefault(r["parent_agent_id"], []).append(
                {"id": r["id"], "name": r["name"], "owner_user_id": r["owner_user_id"], "status": r["status"]}
            )
        return children

    def set_place(
        self, agent_id: str, *, parent_agent_id: str | None, unit_path: list[str] | None, owner_id: str | None = None
    ) -> bool:
        with self._engine.begin() as conn:
            if owner_id:
                conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"agent_place:{owner_id}"})
                if parent_agent_id and (
                    parent_agent_id == agent_id or agent_id in _ancestors_on(conn, parent_agent_id)
                ):
                    return False
            conn.execute(
                sa.text(
                    "UPDATE agents SET parent_agent_id = :p, unit_path = CAST(:u AS jsonb), updated_at = now() "
                    "WHERE id = :a"
                ),
                {"a": agent_id, "p": parent_agent_id, "u": json.dumps(unit_path) if unit_path else None},
            )
        return True

    def detach(self, agent_id: str) -> dict[str, Any]:
        with self._engine.begin() as conn:
            return detach_on(conn, agent_id)

    def transfer_owner(self, agent_id: str, *, from_user_id: str, to_user_id: str, slug: str) -> dict[str, Any] | None:
        from src.agents_managed import assert_unmanaged
        from src.repositories.agent_questions_pg import clear_backup_on
        from src.repositories.agents_pg import transfer_owner_on

        assert_unmanaged(agent_id)
        with self._engine.connect() as conn, conn.begin() as tx:
            conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"agent_place:{from_user_id}"})
            kept = _inherited_units_on(conn, agent_id)
            place = detach_on(conn, agent_id)
            if not transfer_owner_on(conn, agent_id, from_user_id=from_user_id, to_user_id=to_user_id, slug=slug):
                tx.rollback()
                return None
            for child in place["children"]:
                path = kept.get(child["id"])
                if path:
                    conn.execute(
                        sa.text(
                            "UPDATE agents SET unit_path = CAST(:u AS jsonb) "
                            "WHERE id = :c AND parent_agent_id IS NULL AND unit_path IS NULL"
                        ),
                        {"c": child["id"], "u": json.dumps(path)},
                    )
            conn.execute(
                sa.text("UPDATE agents SET unit_path = NULL WHERE id = :a AND unit_path IS NOT NULL"), {"a": agent_id}
            )
            conn.execute(sa.text("DELETE FROM agent_units WHERE lead_agent_id = :a"), {"a": agent_id})
            clear_backup_on(conn, agent_id)
        return place

    def ancestors(self, agent_id: str) -> list[str]:
        with self._engine.connect() as conn:
            return _ancestors_on(conn, agent_id)

    def orphans(self) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT a.id, a.name, a.status, a.owner_user_id, u.email AS owner_email, "
                        "u.name AS owner_name, u.deactivated_at AS owner_deactivated_at "
                        f"FROM {ORPHAN_SOURCE} WHERE {ORPHAN_PREDICATE} "
                        "ORDER BY u.deactivated_at, lower(a.name), a.id"
                    )
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]
