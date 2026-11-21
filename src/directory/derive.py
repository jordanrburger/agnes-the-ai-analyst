from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

import sqlalchemy as sa

from src.directory.changes import entries_for, record
from src.directory.departure import INCLUDED_FIELD, current_main
from src.directory.sync import SYNC_FIELDS, SYNC_SOURCES, departure_grace_days
from src.directory.units import unit_path_of

ADMIN_SOURCE = "admin"
HIDDEN_FIELD = "hidden"
HELD_FIELD = INCLUDED_FIELD
IGNORED_FIELD = "ignored"
EDIT_FIELDS = (*SYNC_FIELDS, HIDDEN_FIELD)
REVIEW_FIELDS = (HELD_FIELD, IGNORED_FIELD)
RELEASABLE_FIELDS = (*EDIT_FIELDS, *REVIEW_FIELDS)
HOLDING_EDIT_SQL = "field NOT IN ('hidden', 'ignored')"
COLUMNS = ("unit", "unit_path", "manager_email", "title", "name")
ATTRIBUTE_COLUMNS = "email, source, unit, unit_path, manager_email, title, name, updated_at"
_MERGE_LOCK = "directory_merge"


def lock_all(conn: sa.Connection) -> None:
    conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": _MERGE_LOCK})


def lock_emails(conn: sa.Connection, emails: Iterable[str]) -> None:
    wanted = sorted({e for e in emails if e})
    if not wanted:
        return
    conn.execute(sa.text("SELECT pg_advisory_xact_lock_shared(hashtext(:k))"), {"k": _MERGE_LOCK})
    for email in wanted:
        conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"{_MERGE_LOCK}:{email}"})


def row_of(mapping: Any) -> dict[str, Any]:
    row = dict(mapping)
    path = row.get("unit_path")
    if isinstance(path, str):
        row["unit_path"] = json.loads(path)
    filled = row.get("filled_from")
    if isinstance(filled, str):
        row["filled_from"] = json.loads(filled)
    return row


def unit_value(row: dict[str, Any]) -> tuple[str, ...] | None:
    path = unit_path_of(row.get("unit"), row.get("unit_path"))
    return tuple(path) if path else None


def field_value(row: dict[str, Any], name: str) -> Any:
    if name == "unit":
        return unit_value(row)
    value = row.get(name)
    return value if value else None


def sync_precedence(row: dict[str, Any]) -> tuple[bool, int, int, int]:
    source = row["source"]
    index = SYNC_SOURCES.index(source) if source in SYNC_SOURCES else len(SYNC_SOURCES)
    ranked = row.get("source_rank")
    return (row.get("stale_since") is not None, 0 if ranked is not None else 1, ranked or 0, index)


def edit_columns(name: str, value: Any) -> dict[str, Any]:
    if name == "unit":
        held = value if isinstance(value, dict) else {}
        return {"unit": held.get("unit"), "unit_path": held.get("unit_path")}
    return {name: value}


def edit_value_of(name: str, columns: dict[str, Any]) -> Any:
    if name == "unit":
        return {"unit": columns.get("unit"), "unit_path": columns.get("unit_path") or None}
    return columns.get(name) or None


def _columns_of(row: dict[str, Any], name: str) -> dict[str, Any]:
    if name == "unit":
        return {"unit": row.get("unit"), "unit_path": row.get("unit_path")}
    return {name: row.get(name)}


@dataclass
class Contribution:
    email: str
    edits: dict[str, Any] = field(default_factory=dict)
    imports: list[dict[str, Any]] = field(default_factory=list)
    syncs: list[dict[str, Any]] = field(default_factory=list)
    past_grace: bool = False
    main_set: bool = False


def _pick(contribution: Contribution, name: str, edits: dict[str, Any]) -> tuple[dict[str, Any], str | None]:
    if name in edits:
        return edit_columns(name, edits[name]), ADMIN_SOURCE
    for held in contribution.imports:
        if name not in held["present_fields"]:
            continue
        candidate = _columns_of(held["fields"], name)
        if field_value(candidate, name) is not None or name in held["held_empty"]:
            return candidate, held["source"]
    for held in contribution.syncs:
        candidate = _columns_of(held, name)
        if field_value(candidate, name) is not None:
            return candidate, held["source"]
        if held.get("stale_since") is None and name in held["held_empty"]:
            return candidate, held["source"]
    return _columns_of({}, name), None


def resolve(contribution: Contribution, *, with_edits: bool = True) -> dict[str, Any] | None:
    edits = contribution.edits if with_edits else {}
    if contribution.past_grace or edits.get(HIDDEN_FIELD):
        return None
    if (
        contribution.main_set
        and contribution.syncs
        and not contribution.imports
        and INCLUDED_FIELD not in contribution.edits
    ):
        return None
    edited = {name for name in edits if name in SYNC_FIELDS}
    if contribution.imports:
        source: str | None = contribution.imports[0]["source"]
    elif edited or INCLUDED_FIELD in contribution.edits:
        source = ADMIN_SOURCE
    elif contribution.syncs:
        source = contribution.syncs[0]["source"]
    else:
        return None
    values: dict[str, Any] = {}
    provenance: dict[str, str] = {}
    for name in SYNC_FIELDS:
        chosen, origin = _pick(contribution, name, edits)
        values.update(chosen)
        if origin == ADMIN_SOURCE or (origin and origin != source):
            provenance[name] = origin
    path = values.get("unit_path")
    return {
        "unit": values.get("unit") or None,
        "unit_path": list(path) if path else None,
        "manager_email": values.get("manager_email") or None,
        "title": values.get("title") or None,
        "name": values.get("name") or None,
        "source": source,
        "filled_from": provenance or None,
    }


def load_contributions(conn: sa.Connection, person_ids: Iterable[str]) -> dict[str, Contribution]:
    wanted = sorted(set(person_ids))
    if not wanted:
        return {}
    main_set = current_main(conn) is not None
    found = {
        r[0]: Contribution(email=r[1], past_grace=bool(r[2]), main_set=main_set)
        for r in conn.execute(
            sa.text(
                "SELECT id, lower(primary_email), "
                "(status = 'departed' AND departed_at IS NOT NULL "
                "AND departed_at + make_interval(days => :grace) <= now()) "
                "FROM directory_people WHERE id = ANY(:ids)"
            ),
            {"ids": wanted, "grace": departure_grace_days()},
        ).all()
    }
    for person_id, name, value in conn.execute(
        sa.text("SELECT person_id, field, value FROM directory_admin_edits WHERE person_id = ANY(:ids)"),
        {"ids": list(found)},
    ).all():
        found[person_id].edits[name] = value
    for r in conn.execute(
        sa.text(
            "SELECT r.person_id, r.source, r.fields, r.present_fields, o.held_empty FROM directory_source_rows r "
            "JOIN org_sources o ON o.source = r.source JOIN directory_people p ON p.id = r.person_id "
            "WHERE r.person_id = ANY(:ids) AND (r.removed_at IS NULL OR p.status = 'departed') "
            "ORDER BY r.removed_at IS NOT NULL, o.main DESC, o.rank NULLS LAST, r.source"
        ),
        {"ids": list(found)},
    ).all():
        fields = json.loads(r[2]) if isinstance(r[2], str) else r[2] or {}
        found[r[0]].imports.append(
            {
                "source": r[1],
                "fields": fields,
                "present_fields": set(r[3] or ()),
                "held_empty": frozenset(r[4] or ()),
            }
        )
    for sync_row in (
        conn.execute(
            sa.text(
                "SELECT r.person_id, r.source, r.unit, r.unit_path, r.manager_email, r.title, r.name, "
                "r.stale_since, o.rank AS source_rank, o.held_empty AS source_held_empty "
                "FROM directory_sync_rows r LEFT JOIN org_sources o ON o.source = r.source "
                "WHERE r.person_id = ANY(:ids)"
            ),
            {"ids": list(found)},
        )
        .mappings()
        .all()
    ):
        held = row_of(sync_row)
        held["source_rank"] = sync_row["source_rank"]
        held["held_empty"] = frozenset(sync_row["source_held_empty"] or ())
        found[held["person_id"]].syncs.append(held)
    for contribution in found.values():
        contribution.syncs.sort(key=sync_precedence)
    return found


def source_values(
    conn: sa.Connection, person_ids: Iterable[str]
) -> dict[str, tuple[dict[str, Any] | None, dict[str, str]]]:
    found: dict[str, tuple[dict[str, Any] | None, dict[str, str]]] = {}
    for person_id, contribution in load_contributions(conn, person_ids).items():
        origins = {name: origin for name in SYNC_FIELDS if (origin := _pick(contribution, name, {})[1])}
        found[person_id] = (resolve(contribution, with_edits=False), origins)
    return found


_UPSERT = """INSERT INTO user_org_attributes
     (email, source, unit, unit_path, manager_email, title, name, updated_at, filled_from)
   VALUES (:email, :source, :unit, CAST(:unit_path AS jsonb), :manager_email, :title, :name,
           now(), CAST(:filled_from AS jsonb))
   ON CONFLICT (email) DO UPDATE SET
     source = EXCLUDED.source,
     unit = EXCLUDED.unit,
     unit_path = EXCLUDED.unit_path,
     manager_email = EXCLUDED.manager_email,
     title = EXCLUDED.title,
     name = EXCLUDED.name,
     filled_from = EXCLUDED.filled_from,
     updated_at = CASE WHEN :touched THEN now() ELSE user_org_attributes.updated_at END"""


def canonical_managers(conn: sa.Connection, emails: Iterable[str]) -> dict[str, str]:
    wanted = sorted({e for e in emails if e})
    if not wanted:
        return {}
    return {
        r[0]: r[1]
        for r in conn.execute(
            sa.text(
                "SELECT lower(i.value), lower(p.primary_email) FROM directory_identities i "
                "JOIN directory_people p ON p.id = i.person_id "
                "WHERE i.kind = 'alias' AND lower(i.value) = ANY(:wanted) "
                "AND lower(p.primary_email) <> lower(i.value) "
                "AND NOT EXISTS (SELECT 1 FROM directory_identities e "
                "WHERE e.kind = 'email' AND lower(e.value) = lower(i.value))"
            ),
            {"wanted": wanted},
        ).all()
    }


def derive(
    conn: sa.Connection, person_ids: Iterable[str], *, locked: bool = False, log_changes: bool = True
) -> dict[str, list[str]]:
    contributions = load_contributions(conn, person_ids)
    if not contributions:
        return {}
    emails = sorted(c.email for c in contributions.values())
    if not locked:
        lock_emails(conn, emails)
    visible = {
        r["email"]: row_of(r)
        for r in conn.execute(
            sa.text(
                f"SELECT {ATTRIBUTE_COLUMNS}, filled_from FROM user_org_attributes WHERE email = ANY(:emails) FOR UPDATE"
            ),
            {"emails": emails},
        )
        .mappings()
        .all()
    }
    changed: dict[str, list[str]] = {}
    writes: list[dict[str, Any]] = []
    logged: list[dict[str, Any]] = []
    removals: list[str] = []
    resolved = {c.email: resolve(c) for c in contributions.values()}
    canonical = canonical_managers(conn, (r["manager_email"] for r in resolved.values() if r and r["manager_email"]))
    for contribution in sorted(contributions.values(), key=lambda c: c.email):
        email = contribution.email
        new = resolved[email]
        if new is not None and new["manager_email"] in canonical:
            new["manager_email"] = canonical[new["manager_email"]]
        old = visible.get(email)
        if new is None:
            if old is not None:
                removals.append(email)
            continue
        before = old or {}
        fields = [f for f in SYNC_FIELDS if field_value(before, f) != field_value(new, f)]
        raw_same = old is not None and all((old.get(c) or None) == (new.get(c) or None) for c in COLUMNS)
        if (
            old is not None
            and not fields
            and raw_same
            and old["source"] == new["source"]
            and (old.get("filled_from") or None) == new["filled_from"]
        ):
            continue
        if log_changes and (old is None or fields):
            logged.extend(entries_for(email, old, new, new["source"]))
        writes.append(
            {
                "email": email,
                "source": new["source"],
                "unit": new["unit"],
                "unit_path": json.dumps(new["unit_path"]) if new["unit_path"] else None,
                "manager_email": new["manager_email"],
                "title": new["title"],
                "name": new["name"],
                "filled_from": json.dumps(new["filled_from"]) if new["filled_from"] else None,
                "touched": bool(fields) or old is None or old["source"] != new["source"],
            }
        )
        if fields:
            changed[email] = fields
    if removals:
        conn.execute(sa.text("DELETE FROM user_org_attributes WHERE email = ANY(:emails)"), {"emails": removals})
    if writes:
        if any(w["source"] == ADMIN_SOURCE for w in writes):
            ensure_admin_source(conn)
        conn.execute(sa.text(_UPSERT), writes)
    record(conn, logged)
    from src.directory.unit_groups import sync_members

    sync_members(conn, contributions, log=log_changes)
    return changed


def ensure_admin_source(conn: sa.Connection, imported_by: str | None = None) -> None:
    conn.execute(
        sa.text(
            """INSERT INTO org_sources
                 (source, generated_at, imported_at, imported_by, row_count, matched_count, unmatched_count, kind)
               VALUES (:source, now(), now(), :imported_by, 0, 0, 0, 'admin')
               ON CONFLICT (source) DO NOTHING"""
        ),
        {"source": ADMIN_SOURCE, "imported_by": imported_by},
    )
