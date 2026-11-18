from __future__ import annotations

import dataclasses
import hashlib
import json
from collections.abc import Iterable
from typing import Any

import sqlalchemy as sa

from src.directory.departure import INCLUDED_FIELD, current_main, decide, load_holdings
from src.directory.pairing import email_holders, people_referring_to, rename_email
from src.directory.scim import primary_email as scim_primary_email
from src.directory.sync import SYNC_FIELDS, departure_grace_days

MAIN_KINDS = ("import", "scim")
SAMPLE = 20
_GROUPS = ("leaving", "edited_leaving", "returning", "departures", "primary_emails")

_PENDING_RENAMES = """SELECT r.person_id, lower(r.email) FROM directory_source_rows r
     JOIN org_sources o ON o.source = r.source
     JOIN directory_people p ON p.id = r.person_id
     WHERE r.source = :source AND o.kind = 'import' AND r.removed_at IS NULL
       AND lower(r.email) <> lower(p.primary_email)
       AND EXISTS (SELECT 1 FROM directory_identities i
                   WHERE i.person_id = r.person_id AND i.kind = 'alias' AND lower(i.value) = lower(r.email))
       AND NOT EXISTS (SELECT 1 FROM directory_identities i
                       WHERE i.person_id <> r.person_id AND i.kind IN ('email', 'alias')
                         AND lower(i.value) = lower(r.email))
       AND NOT EXISTS (SELECT 1 FROM directory_source_rows s
                       WHERE s.source = r.source AND s.removed_at IS NULL
                         AND lower(s.email) = lower(p.primary_email))
     ORDER BY lower(r.email), r.person_id"""


_EXPIRED_ROW = "r.removed_at IS NOT NULL AND r.removed_at + make_interval(days => :grace) <= now()"
_LISTED_NOW = "EXISTS (SELECT 1 FROM user_org_attributes a WHERE a.email = lower(p.primary_email))"
_PROVIDER_ONLY = """SELECT p.id, lower(p.primary_email),
          EXISTS (SELECT 1 FROM directory_admin_edits e
                  WHERE e.person_id = p.id AND e.field = ANY(:value_fields))
   FROM directory_people p
   WHERE EXISTS (SELECT 1 FROM directory_sync_rows s WHERE s.person_id = p.id)
     AND NOT EXISTS (SELECT 1 FROM directory_source_rows r WHERE r.person_id = p.id{rows})
     AND NOT EXISTS (SELECT 1 FROM directory_admin_edits e
                     WHERE e.person_id = p.id AND e.field IN (:included, 'hidden')){people}
   ORDER BY lower(p.primary_email), p.id"""


class MainSourceError(Exception):
    def __init__(self, code: str, message: str, status: int) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def provider_only_people(conn: sa.Connection) -> list[dict[str, Any]]:
    return _provider_only(conn, after_purge=False, listed_now=False)


def _provider_only(conn: sa.Connection, *, after_purge: bool, listed_now: bool) -> list[dict[str, Any]]:
    query = _PROVIDER_ONLY.format(
        rows=f" AND NOT ({_EXPIRED_ROW})" if after_purge else "",
        people=f" AND {_LISTED_NOW}" if listed_now else "",
    )
    rows = conn.execute(
        sa.text(query),
        {"value_fields": list(SYNC_FIELDS), "included": INCLUDED_FIELD, "grace": departure_grace_days()},
    ).all()
    names = names_of(conn, [r[0] for r in rows])
    return [{"person_id": r[0], "email": r[1], "name": names.get(r[0]), "edited": bool(r[2])} for r in rows]


def names_of(conn: sa.Connection, person_ids: Iterable[str]) -> dict[str, str | None]:
    wanted = sorted(set(person_ids))
    if not wanted:
        return {}
    return {
        r[0]: r[1]
        for r in conn.execute(
            sa.text(
                """SELECT p.id, COALESCE(a.name, (
                     SELECT s.name FROM directory_sync_rows s LEFT JOIN org_sources o ON o.source = s.source
                     WHERE s.person_id = p.id AND s.name IS NOT NULL
                     ORDER BY o.rank NULLS LAST, s.source LIMIT 1))
                   FROM directory_people p LEFT JOIN user_org_attributes a ON a.email = lower(p.primary_email)
                   WHERE p.id = ANY(:ids)"""
            ),
            {"ids": wanted},
        ).all()
    }


def _people(conn: sa.Connection, person_ids: Iterable[str]) -> dict[str, dict[str, Any]]:
    wanted = sorted(set(person_ids))
    if not wanted:
        return {}
    emails = {
        r[0]: r[1]
        for r in conn.execute(
            sa.text("SELECT id, lower(primary_email) FROM directory_people WHERE id = ANY(:ids)"), {"ids": wanted}
        ).all()
    }
    names = names_of(conn, emails)
    return {p: {"person_id": p, "email": e, "name": names.get(p)} for p, e in emails.items()}


def _group(items: list[dict[str, Any]]) -> dict[str, Any]:
    ordered = sorted(items, key=lambda i: (i["email"], i["person_id"]))
    return {"count": len(ordered), "sample": ordered[:SAMPLE]}


def _pending_renames(conn: sa.Connection, source: str) -> list[tuple[str, str]]:
    return [(r[0], r[1]) for r in conn.execute(sa.text(_PENDING_RENAMES), {"source": source}).all()]


def _scim_renames(conn: sa.Connection, source: str) -> list[tuple[str, str]]:
    pushed = [
        (person_id, email, primary)
        for person_id, raw, primary in conn.execute(
            sa.text(
                "SELECT r.person_id, r.raw, lower(p.primary_email) FROM directory_scim_resources r "
                "JOIN directory_people p ON p.id = r.person_id WHERE r.source = :source"
            ),
            {"source": source},
        ).all()
        if (email := scim_primary_email(raw or {})) and email != primary
    ]
    holders = email_holders(conn, [email for _, email, _ in pushed])
    return sorted(
        {(person_id, email) for person_id, email, _ in pushed if not (holders.get(email, set()) - {person_id})}
    )


def _statuses(
    conn: sa.Connection, current: str | None, target: str | None
) -> tuple[dict[str, tuple[str, str]], set[str]]:
    grace = {"grace": departure_grace_days()}
    expired = {
        (r[0], r[1])
        for r in conn.execute(
            sa.text(f"SELECT r.person_id, r.source FROM directory_source_rows r WHERE {_EXPIRED_ROW}"), grace
        ).all()
    }
    holdings = load_holdings(conn)
    past_grace: set[str] = set()
    found: dict[str, tuple[str, str]] = {}
    for person_id, status, past in conn.execute(
        sa.text(
            "SELECT id, status, departed_at IS NOT NULL AND departed_at + make_interval(days => :grace) <= now() "
            "FROM directory_people"
        ),
        grace,
    ).all():
        if past:
            past_grace.add(person_id)
        held = [h for h in holdings.get(person_id, []) if not (h.removed and (person_id, h.source) in expired)]
        before = decide(held, main_set=current is not None) or status
        rebased = [dataclasses.replace(h, main=h.source == target) for h in held]
        found[person_id] = (before, decide(rebased, main_set=target is not None) or status)
    return found, past_grace


def _plan_id(source: str | None, current: str | None, ids: dict[str, list[Any]]) -> str:
    body = {"source": source, "current": current, **{name: sorted(ids[name]) for name in _GROUPS}}
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


def _target_kind(conn: sa.Connection, target: str) -> str:
    kind = conn.execute(sa.text("SELECT kind FROM org_sources WHERE source = :s"), {"s": target}).scalar()
    if kind is None:
        raise MainSourceError("directory_source_not_found", f"No source named {target!r}.", 404)
    if kind not in MAIN_KINDS:
        raise MainSourceError(
            "main_source_not_eligible",
            f"{target!r} cannot be the main source: only an import, API, job or SCIM source can.",
            422,
        )
    return str(kind)


def plan_main_source(conn: sa.Connection, target: str | None) -> dict[str, Any]:
    kind = _target_kind(conn, target) if target is not None else None
    current = current_main(conn)
    ids: dict[str, list[Any]] = {name: [] for name in _GROUPS}
    found: dict[str, list[dict[str, Any]]] = {name: [] for name in _GROUPS}
    if target != current:
        statuses, past_grace = _statuses(conn, current, target)
        if target is not None and current is None:
            moving = _provider_only(conn, after_purge=True, listed_now=True)
            found["leaving"] = [_card(p) for p in moving if not p["edited"]]
            found["edited_leaving"] = [_card(p) for p in moving if p["edited"]]
        elif target is None and current is not None:
            found["returning"] = [
                _card(p)
                for p in _provider_only(conn, after_purge=True, listed_now=False)
                if not (statuses[p["person_id"]][1] == "departed" and p["person_id"] in past_grace)
            ]
        for name in ("leaving", "edited_leaving", "returning"):
            ids[name] = [p["person_id"] for p in found[name]]
        departures = [(p, before, after) for p, (before, after) in statuses.items() if before != after]
        renames = (
            []
            if target is None
            else (_pending_renames(conn, target) if kind == "import" else _scim_renames(conn, target))
        )
        cards = _people(conn, [d[0] for d in departures] + [r[0] for r in renames])
        found["departures"] = [{**cards[p], "before": before, "after": after} for p, before, after in departures]
        found["primary_emails"] = [{**cards[p], "new_email": email} for p, email in renames]
        ids["departures"] = [[p, after] for p, _, after in departures]
        ids["primary_emails"] = [[p, email] for p, email in renames]
    return {
        "source": target,
        "current": current,
        "plan_id": _plan_id(target, current, ids),
        **{name: _group(found[name]) for name in _GROUPS},
    }


def _card(person: dict[str, Any]) -> dict[str, Any]:
    return {"person_id": person["person_id"], "email": person["email"], "name": person["name"]}


def apply_main_renames(conn: sa.Connection, source: str) -> set[str]:
    if not conn.execute(sa.text("SELECT main FROM org_sources WHERE source = :s"), {"s": source}).scalar():
        return set()
    touched: set[str] = set()
    for person_id, email in _pending_renames(conn, source):
        old = rename_email(conn, person_id, email)
        touched.add(person_id)
        touched |= people_referring_to(conn, old)
    return touched
