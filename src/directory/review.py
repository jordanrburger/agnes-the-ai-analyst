from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from typing import Any

import sqlalchemy as sa

from src.directory.departure import ADMIN_HOLD, current_main, deciding_holder, load_holdings
from src.directory.derive import IGNORED_FIELD, row_of, sync_precedence
from src.directory.main_source import names_of, provider_only_people
from src.directory.sync import is_departure

_FINGERPRINT_FIELDS = (
    "source",
    "external_id",
    "account_status",
    "email",
    "unit_path",
    "manager_email",
    "title",
    "name",
)
_SYNC_COLUMNS = (
    "r.person_id, r.source, r.external_id, r.account_status, r.email, r.unit, r.unit_path, "
    "r.manager_email, r.title, r.name, r.stale_since, o.rank AS source_rank"
)


def provider_fingerprint(rows: Iterable[Mapping[str, Any]]) -> str:
    parts = sorted(
        [json.dumps(row.get(name), sort_keys=True, default=str) for name in _FINGERPRINT_FIELDS] for row in rows
    )
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


def _sync_rows(conn: sa.Connection, person_ids: Iterable[str]) -> dict[str, list[dict[str, Any]]]:
    wanted = sorted(set(person_ids))
    found: dict[str, list[dict[str, Any]]] = {}
    if not wanted:
        return found
    rows = (
        conn.execute(
            sa.text(
                f"SELECT {_SYNC_COLUMNS} FROM directory_sync_rows r LEFT JOIN org_sources o ON o.source = r.source "
                "WHERE r.person_id = ANY(CAST(:ids AS text[]))"
            ),
            {"ids": wanted},
        )
        .mappings()
        .all()
    )
    for raw in rows:
        row = row_of(raw)
        found.setdefault(row["person_id"], []).append(row)
    for held in found.values():
        held.sort(key=sync_precedence)
    return found


def _providers(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {"source": r["source"], "account_status": r["account_status"]} for r in sorted(rows, key=lambda r: r["source"])
    ]


def _first(rows: list[dict[str, Any]], name: str) -> Any:
    return next((r[name] for r in rows if r.get(name)), None)


def _page(items: list[dict[str, Any]], limit: int, after: tuple[str, str] | None) -> tuple[list[dict[str, Any]], bool]:
    ordered = sorted(items, key=lambda i: (i["email"], i["person_id"]))
    if after is not None:
        ordered = [i for i in ordered if (i["email"], i["person_id"]) > after]
    return ordered[:limit], len(ordered) > limit


def _user_ids(conn: sa.Connection, person_ids: Iterable[str]) -> dict[str, str | None]:
    wanted = sorted(set(person_ids))
    if not wanted:
        return {}
    return {
        r[0]: r[1]
        for r in conn.execute(
            sa.text("SELECT id, user_id FROM directory_people WHERE id = ANY(CAST(:ids AS text[]))"), {"ids": wanted}
        ).all()
    }


def _ignored(conn: sa.Connection, person_ids: Iterable[str]) -> dict[str, str | None]:
    wanted = sorted(set(person_ids))
    if not wanted:
        return {}
    return {
        r[0]: r[1]
        for r in conn.execute(
            sa.text(
                "SELECT person_id, value ->> 'fingerprint' FROM directory_admin_edits "
                "WHERE field = :field AND person_id = ANY(CAST(:ids AS text[]))"
            ),
            {"field": IGNORED_FIELD, "ids": wanted},
        ).all()
    }


def fingerprint_of(conn: sa.Connection, person_id: str) -> str:
    return provider_fingerprint(_sync_rows(conn, [person_id]).get(person_id, []))


def only_in_provider(
    conn: sa.Connection, limit: int, after: tuple[str, str] | None
) -> tuple[list[dict[str, Any]], bool]:
    if current_main(conn) is None:
        return [], False
    people = provider_only_people(conn)
    ids = [p["person_id"] for p in people]
    rows = _sync_rows(conn, ids)
    ignored = _ignored(conn, ids)
    items = []
    for person in people:
        held = rows.get(person["person_id"], [])
        if not any(not is_departure(r["source"], r["account_status"]) for r in held):
            continue
        if ignored.get(person["person_id"]) == provider_fingerprint(held):
            continue
        items.append({**person, "title": _first(held, "title"), "unit_path": _first(held, "unit_path"), "held": held})
    page, more = _page(items, limit, after)
    users = _user_ids(conn, [i["person_id"] for i in page])
    return [
        {
            "person_id": i["person_id"],
            "email": i["email"],
            "name": i["name"],
            "user_id": users.get(i["person_id"]),
            "title": i["title"],
            "unit_path": i["unit_path"],
            "providers": _providers(i["held"]),
            "edited": i["edited"],
        }
        for i in page
    ], more


def provider_notices(
    conn: sa.Connection, limit: int, after: tuple[str, str] | None
) -> tuple[list[dict[str, Any]], bool]:
    candidates = {
        r[0]: r[1]
        for r in conn.execute(
            sa.text(
                "SELECT p.id, lower(p.primary_email) FROM directory_people p WHERE p.status = 'active' "
                "AND EXISTS (SELECT 1 FROM directory_sync_rows s WHERE s.person_id = p.id "
                "AND s.account_status <> 'active')"
            )
        ).all()
    }
    holdings = load_holdings(conn, candidates)
    rows = _sync_rows(conn, candidates)
    items = []
    for person_id, email in candidates.items():
        holder = deciding_holder(holdings.get(person_id, []))
        held = rows.get(person_id, [])
        if holder is None or not any(is_departure(r["source"], r["account_status"]) for r in held):
            continue
        items.append(
            {
                "person_id": person_id,
                "email": email,
                "held_by": holder.source,
                "admin_held": holder.kind == ADMIN_HOLD,
                "held": held,
            }
        )
    page, more = _page(items, limit, after)
    names = names_of(conn, [i["person_id"] for i in page])
    users = _user_ids(conn, [i["person_id"] for i in page])
    return [
        {
            "person_id": i["person_id"],
            "email": i["email"],
            "name": names.get(i["person_id"]),
            "user_id": users.get(i["person_id"]),
            "held_by": i["held_by"],
            "admin_held": i["admin_held"],
            "providers": _providers(i["held"]),
        }
        for i in page
    ], more
