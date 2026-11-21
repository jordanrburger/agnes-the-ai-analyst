from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from typing import Any

import sqlalchemy as sa

from src.directory.changes import record
from src.directory.departure import current_main, decide, first_holder, load_holdings
from src.directory.derive import ADMIN_SOURCE, HELD_FIELD, HOLDING_EDIT_SQL
from src.directory.sync import (
    LIST_FIELDS,
    SYNC_PREFIX,
    ListedUser,
    clean_profile,
    is_departure,
)
from src.directory.unmatched import AMBIGUOUS, DUPLICATE_EMAIL, EMAIL_TAKEN, NO_EMAIL, checked_listing, checked_reason
from src.user_identity import normalize_email

ROW_COLUMNS = (
    "source, email, user_id, external_id, unit, unit_path, manager_email, title, name, stale_since, person_id, "
    "manager_external_id, aliases, account_status, photo_etag"
)


@dataclass
class Applied:
    outcome: str
    person_id: str | None = None
    created: bool = False
    renamed_from: str | None = None
    reason: str | None = None
    touched: set[str] = field(default_factory=set)


VENDOR_IDENTITY_KINDS = frozenset({"scim"})


def provider_of(source: str) -> str:
    return source[len(SYNC_PREFIX) :] if source.startswith(SYNC_PREFIX) else source


def scope_sql(kind: str) -> str:
    return " AND source = :scope" if kind in VENDOR_IDENTITY_KINDS else ""


def _holder(conn: sa.Connection, kind: str, value: str, source: str | None = None) -> str | None:
    if kind in VENDOR_IDENTITY_KINDS and source is None:
        raise ValueError(f"A {kind} identity is looked up within its source.")
    found = conn.execute(
        sa.text(
            f"SELECT person_id FROM directory_identities WHERE kind = :kind AND lower(value) = lower(:value){scope_sql(kind)}"
        ),
        {"kind": kind, "value": value, "scope": source},
    ).first()
    return found[0] if found else None


def has_other_identity(conn: sa.Connection, person_id: str, kind: str, value: str, source: str | None) -> bool:
    return (
        conn.execute(
            sa.text(
                "SELECT 1 FROM directory_identities "
                f"WHERE person_id = :p AND kind = :kind AND lower(value) <> lower(:v){scope_sql(kind)}"
            ),
            {"p": person_id, "kind": kind, "v": value, "scope": source},
        ).first()
        is not None
    )


def email_holders(conn: sa.Connection, emails: list[str]) -> dict[str, set[str]]:
    wanted = sorted({e for e in emails if e})
    found: dict[str, set[str]] = {}
    if not wanted:
        return found
    for value, person_id in conn.execute(
        sa.text(
            "SELECT lower(value), person_id FROM directory_identities "
            "WHERE kind IN ('email', 'alias') AND lower(value) = ANY(:emails)"
        ),
        {"emails": wanted},
    ).all():
        found.setdefault(value, set()).add(person_id)
    return found


def add_identity(conn: sa.Connection, person_id: str, kind: str, value: str, source: str | None = None) -> bool:
    if kind in VENDOR_IDENTITY_KINDS and source is None:
        raise ValueError(f"A {kind} identity belongs to a source.")
    result = conn.execute(
        sa.text(
            "INSERT INTO directory_identities (person_id, kind, value, source) "
            "VALUES (:person, :kind, :value, :source) ON CONFLICT DO NOTHING"
        ),
        {"person": person_id, "kind": kind, "value": value, "source": source},
    )
    return bool(result.rowcount)


def primary_email(conn: sa.Connection, person_id: str) -> str:
    return str(
        conn.execute(
            sa.text("SELECT lower(primary_email) FROM directory_people WHERE id = :id"), {"id": person_id}
        ).scalar_one()
    )


def canonical_email(conn: sa.Connection, email: str) -> str:
    holders = email_holders(conn, [email]).get(email)
    if holders and len(holders) == 1:
        return primary_email(conn, next(iter(holders)))
    return email


def rename_email(conn: sa.Connection, person_id: str, new_email: str) -> str:
    old = primary_email(conn, person_id)
    conn.execute(
        sa.text("DELETE FROM directory_identities WHERE person_id = :p AND kind = 'alias' AND lower(value) = :new"),
        {"p": person_id, "new": new_email},
    )
    conn.execute(
        sa.text("UPDATE directory_people SET primary_email = :new WHERE id = :p"), {"p": person_id, "new": new_email}
    )
    conn.execute(
        sa.text(
            "UPDATE directory_identities SET kind = 'alias' "
            "WHERE person_id = :p AND kind = 'email' AND lower(value) = :old"
        ),
        {"p": person_id, "old": old},
    )
    add_identity(conn, person_id, "email", new_email)
    conn.execute(sa.text("DELETE FROM user_org_attributes WHERE email = :old"), {"old": old})
    return old


def source_order(conn: sa.Connection, source: str) -> tuple[int, int, int, int, int, str]:
    from src.directory.derive import SYNC_SOURCES

    row = conn.execute(sa.text("SELECT main, kind, rank FROM org_sources WHERE source = :s"), {"s": source}).first()
    main, kind, rank = (row[0], row[1], row[2]) if row else (False, None, None)
    index = SYNC_SOURCES.index(source) if source in SYNC_SOURCES else len(SYNC_SOURCES)
    return (0 if main else 1, 1 if kind == "sync" else 0, 0 if rank is not None else 1, rank or 0, index, source)


def may_set_primary_email(conn: sa.Connection, person_id: str, source: str) -> bool:
    holders = {
        r[0]
        for r in conn.execute(
            sa.text(
                "SELECT source FROM directory_sync_rows WHERE person_id = :p AND stale_since IS NULL "
                "AND account_status NOT IN ('disabled', 'deleted') "
                "UNION SELECT source FROM directory_source_rows WHERE person_id = :p AND removed_at IS NULL"
            ),
            {"p": person_id},
        ).all()
    }
    holders.add(source)
    return source_order(conn, source) == min(source_order(conn, h) for h in holders)


def people_referring_to(conn: sa.Connection, email: str) -> set[str]:
    found: set[str] = set()
    queries = (
        "SELECT person_id FROM directory_sync_rows WHERE lower(manager_email) = :email AND person_id IS NOT NULL",
        "SELECT person_id FROM directory_source_rows WHERE lower(fields ->> 'manager_email') = :email",
        "SELECT person_id FROM directory_admin_edits WHERE field = 'manager_email' AND lower(value #>> '{}') = :email",
    )
    for query in queries:
        found.update(r[0] for r in conn.execute(sa.text(query), {"email": email}).all())
    return found


def _existing_row(conn: sa.Connection, source: str, external_id: str) -> dict[str, Any] | None:
    row = (
        conn.execute(
            sa.text(f"SELECT {ROW_COLUMNS} FROM directory_sync_rows WHERE source = :s AND external_id = :e LIMIT 1"),
            {"s": source, "e": external_id},
        )
        .mappings()
        .first()
    )
    if row is None:
        return None
    held = dict(row)
    path = held.get("unit_path")
    held["unit_path"] = json.loads(path) if isinstance(path, str) else path
    return held


def _merged(user: ListedUser, row: dict[str, Any] | None) -> dict[str, Any]:
    present = user.present
    held = row or {}

    def pick(flag: str, new: Any, old: Any) -> Any:
        return new if flag in present else old

    email = normalize_email(user.email) if "email" in present and user.email else (held.get("email") or "")
    manager_present = "manager" in present
    if "unit" in present:
        unit_path = list(user.unit_path) if user.unit_path else None
    else:
        unit_path = held.get("unit_path")
    if "aliases" in present:
        aliases = [normalize_email(a) for a in user.aliases if a]
    elif "aliases_add" in present:
        aliases = list(dict.fromkeys([*(held.get("aliases") or []), *(normalize_email(a) for a in user.aliases if a)]))
    else:
        aliases = list(held.get("aliases") or [])
    return {
        "email": email or None,
        "name": pick("name", user.name, held.get("name")),
        "title": pick("title", user.title, held.get("title")),
        "unit_path": unit_path,
        "manager_external_id": user.manager_external_id if manager_present else held.get("manager_external_id"),
        "manager_email": user.manager_email if manager_present else held.get("manager_email"),
        "manager_present": manager_present,
        "aliases": aliases,
        "employee_id": user.employee_id if "employee_id" in present else None,
        "account_status": user.account_status if "status" in present else held.get("account_status") or "active",
    }


def profile_json(merged: dict[str, Any]) -> dict[str, Any]:
    keys = (
        "email",
        "name",
        "title",
        "unit_path",
        "manager_external_id",
        "manager_email",
        "aliases",
        "employee_id",
        "account_status",
    )
    return {k: merged.get(k) for k in keys}


def listed_from_profile(external_id: str, profile: dict[str, Any]) -> ListedUser:
    path = profile.get("unit_path")
    return ListedUser(
        external_id=external_id,
        email=profile.get("email"),
        present=LIST_FIELDS,
        name=profile.get("name"),
        title=profile.get("title"),
        unit_path=tuple(path) if path else None,
        manager_external_id=profile.get("manager_external_id"),
        manager_email=profile.get("manager_email"),
        aliases=tuple(profile.get("aliases") or ()),
        employee_id=profile.get("employee_id"),
        account_status=profile.get("account_status") or "active",
    )


def flag_unmatched(
    conn: sa.Connection,
    source: str,
    external_id: str,
    merged: dict[str, Any],
    reason: str,
    candidates: list[str],
    extra: dict[str, Any] | None = None,
) -> None:
    checked_reason(reason)
    checked_listing(
        conn.execute(sa.text("SELECT kind FROM org_sources WHERE source = :source"), {"source": source}).scalar(),
        source,
    )
    cards = [{"person_id": c, "email": primary_email(conn, c)} for c in sorted(candidates)]
    conn.execute(
        sa.text(
            """INSERT INTO directory_unmatched
                 (id, source, external_id, email, name, reason, candidates, profile, first_seen_at, last_seen_at)
               VALUES (:id, :source, :external_id, :email, :name, :reason, CAST(:candidates AS jsonb),
                       CAST(:profile AS jsonb), now(), now())
               ON CONFLICT (source, external_id) DO UPDATE SET
                 email = EXCLUDED.email, name = EXCLUDED.name, reason = EXCLUDED.reason,
                 candidates = EXCLUDED.candidates, profile = EXCLUDED.profile, last_seen_at = now()"""
        ),
        {
            "id": uuid.uuid4().hex,
            "source": source,
            "external_id": external_id,
            "email": merged.get("email") or "",
            "name": merged.get("name"),
            "reason": reason,
            "candidates": json.dumps(cards),
            "profile": json.dumps({**profile_json(merged), **(extra or {})}),
        },
    )


def _resolve_manager(
    conn: sa.Connection, provider: str, merged: dict[str, Any], row: dict[str, Any] | None
) -> tuple[str | None, str | None]:
    held = row or {}
    if not merged["manager_present"]:
        return held.get("manager_external_id"), held.get("manager_email")
    external = merged["manager_external_id"]
    if external:
        holder = _holder(conn, provider, external)
        if holder:
            return external, primary_email(conn, holder)
        kept = held.get("manager_email") if held.get("manager_external_id") == external else None
        return external, kept
    raw = merged["manager_email"]
    if not raw:
        return None, None
    cleaned = clean_profile("", unit_path=None, manager=raw, title=None).manager_email
    return None, canonical_email(conn, cleaned) if cleaned else None


def _candidate(
    conn: sa.Connection, provider: str, external_id: str, merged: dict[str, Any], source: str | None = None
) -> tuple[str | None, str | None, list[str]]:
    by_email = email_holders(conn, [merged["email"]]).get(merged["email"], set())
    if len(by_email) > 1:
        return None, AMBIGUOUS, sorted(by_email)
    chosen = next(iter(by_email)) if by_email else None
    if chosen is None:
        by_alias: set[str] = set()
        for holders in email_holders(conn, list(merged["aliases"])).values():
            by_alias.update(holders)
        if len(by_alias) > 1:
            return None, AMBIGUOUS, sorted(by_alias)
        chosen = next(iter(by_alias)) if by_alias else None
    if chosen is None:
        return None, None, []
    if has_other_identity(conn, chosen, provider, external_id, source):
        return None, DUPLICATE_EMAIL, [chosen]
    return chosen, None, [chosen]


def _array_literal(values: list[str]) -> str:
    return "{" + ",".join('"' + v.replace("\\", "").replace('"', "") + '"' for v in values if v) + "}"


def apply_user(conn: sa.Connection, source: str, user: ListedUser, *, linked: bool = False) -> Applied:
    provider = provider_of(source)
    external_id = user.external_id
    row = _existing_row(conn, source, external_id)
    if row is None and (user.removed or (user.email is None and "email" not in user.present)):
        return Applied("skipped")
    if user.removed:
        conn.execute(
            sa.text(
                "UPDATE directory_sync_rows SET account_status = 'deleted', "
                "stale_since = COALESCE(stale_since, now()) WHERE source = :s AND external_id = :e"
            ),
            {"s": source, "e": external_id},
        )
        person = row["person_id"] if row else None
        return Applied("applied", person_id=person, touched={person} if person else set())
    merged = _merged(user, row)
    if not merged["email"]:
        flag_unmatched(conn, source, external_id, {**merged, "email": ""}, NO_EMAIL, [])
        return Applied("unmatched", reason=NO_EMAIL)
    person_id = _holder(conn, provider, external_id)
    if person_id is not None and not linked:
        linked = bool(
            conn.execute(
                sa.text(
                    "SELECT 1 FROM directory_unmatched WHERE source = :s AND external_id = :e "
                    "AND person_id IS NOT NULL LIMIT 1"
                ),
                {"s": source, "e": external_id},
            ).first()
        )
    created = False
    renamed_from = None
    touched: set[str] = set()
    if person_id is None and merged["employee_id"]:
        person_id = _holder(conn, "employee_id", str(merged["employee_id"]))
        if person_id is not None:
            if has_other_identity(conn, person_id, provider, external_id, source):
                person_id = None
            else:
                add_identity(conn, person_id, provider, external_id, source)
    if person_id is None:
        person_id, reason, candidates = _candidate(conn, provider, external_id, merged)
        if reason:
            flag_unmatched(conn, source, external_id, merged, reason, candidates)
            return Applied("unmatched", reason=reason)
        if person_id is None:
            from src.repositories.directory_pg import _person_for_email

            person_id = _person_for_email(conn, merged["email"])
            created = True
        add_identity(conn, person_id, provider, external_id, source)
    current = primary_email(conn, person_id)
    if merged["email"] != current and (linked or not may_set_primary_email(conn, person_id, source)):
        others = email_holders(conn, [merged["email"]]).get(merged["email"], set()) - {person_id}
        if others and not linked:
            flag_unmatched(conn, source, external_id, merged, EMAIL_TAKEN, sorted(others | {person_id}))
            return Applied("unmatched", reason=EMAIL_TAKEN)
        if not others:
            add_identity(conn, person_id, "alias", merged["email"], source)
        merged["email"] = current
    if merged["email"] != current:
        others = email_holders(conn, [merged["email"]]).get(merged["email"], set()) - {person_id}
        if others:
            flag_unmatched(conn, source, external_id, merged, EMAIL_TAKEN, sorted(others | {person_id}))
            return Applied("unmatched", reason=EMAIL_TAKEN)
        renamed_from = rename_email(conn, person_id, merged["email"])
        touched |= people_referring_to(conn, renamed_from)
    primary = primary_email(conn, person_id)
    taken = email_holders(conn, [a for a in merged["aliases"] if a and "@" in a and a != primary])
    for alias in merged["aliases"]:
        if alias and "@" in alias and alias != primary and not (taken.get(alias, set()) - {person_id}):
            add_identity(conn, person_id, "alias", alias, source)
    if merged["employee_id"]:
        add_identity(conn, person_id, "employee_id", str(merged["employee_id"]), source)
    manager_external, manager_email = _resolve_manager(conn, provider, merged, row)
    cleaned = clean_profile(
        external_id, unit_path=merged["unit_path"], manager=manager_email, title=merged["title"], name=merged["name"]
    )
    path = list(cleaned.unit_path) if cleaned.unit_path else None
    departed = is_departure(source, merged["account_status"])
    conn.execute(
        sa.text("DELETE FROM directory_sync_rows WHERE source = :s AND external_id = :e AND lower(email) <> :email"),
        {"s": source, "e": external_id, "email": primary},
    )
    owner = conn.execute(
        sa.text(
            "SELECT external_id FROM directory_sync_rows WHERE source = :s AND email = :email "
            "AND external_id IS NOT NULL AND lower(external_id) <> lower(:e) AND person_id = :p"
        ),
        {"s": source, "email": primary, "e": external_id, "p": person_id},
    ).scalar()
    if owner is not None and _holder(conn, provider, owner) == person_id:
        touched.add(person_id)
        return Applied("applied", person_id=person_id, created=created, renamed_from=renamed_from, touched=touched)
    conn.execute(
        sa.text(
            """INSERT INTO directory_sync_rows
                 (source, email, user_id, external_id, unit, unit_path, manager_email, title, name, reported_at,
                  stale_since, person_id, manager_external_id, aliases, account_status, photo_etag)
               VALUES (:source, :email, (SELECT user_id FROM directory_people WHERE id = :person), :external_id,
                       :unit, CAST(:unit_path AS jsonb), :manager_email, :title, :name, now(),
                       CASE WHEN :departed THEN now() END, :person, :manager_external_id,
                       CAST(:aliases AS text[]), :status, :photo_etag)
               ON CONFLICT (source, email) DO UPDATE SET
                 user_id = EXCLUDED.user_id,
                 external_id = EXCLUDED.external_id,
                 unit = EXCLUDED.unit,
                 unit_path = EXCLUDED.unit_path,
                 manager_email = EXCLUDED.manager_email,
                 title = EXCLUDED.title,
                 name = EXCLUDED.name,
                 reported_at = now(),
                 stale_since = CASE WHEN :departed
                                    THEN COALESCE(directory_sync_rows.stale_since, now()) END,
                 person_id = EXCLUDED.person_id,
                 manager_external_id = EXCLUDED.manager_external_id,
                 aliases = EXCLUDED.aliases,
                 account_status = EXCLUDED.account_status,
                 photo_etag = COALESCE(EXCLUDED.photo_etag, directory_sync_rows.photo_etag)"""
        ),
        {
            "source": source,
            "email": primary,
            "person": person_id,
            "external_id": external_id,
            "unit": path[-1] if path else None,
            "unit_path": json.dumps(path) if path else None,
            "manager_email": cleaned.manager_email,
            "title": cleaned.title,
            "name": cleaned.name,
            "departed": departed,
            "manager_external_id": manager_external,
            "aliases": _array_literal([a for a in merged["aliases"] if a != primary]),
            "status": merged["account_status"],
            "photo_etag": user.photo_etag,
        },
    )
    if user.photo_etag and user.photo_etag != (row or {}).get("photo_etag"):
        conn.execute(
            sa.text("DELETE FROM directory_photos WHERE person_id = :p AND provider = :provider AND content IS NULL"),
            {"p": person_id, "provider": provider},
        )
    conn.execute(
        sa.text("DELETE FROM directory_unmatched WHERE source = :s AND external_id = :e AND person_id IS NULL"),
        {"s": source, "e": external_id},
    )
    touched.add(person_id)
    return Applied("applied", person_id=person_id, created=created, renamed_from=renamed_from, touched=touched)


_HOLDING_SOURCE = """SELECT r.source FROM directory_source_rows r JOIN org_sources o ON o.source = r.source
     WHERE r.person_id = e.person_id AND r.removed_at IS NULL AND o.kind <> 'sync'
     ORDER BY o.main DESC, o.rank NULLS LAST, r.source LIMIT 1"""


def release_holds_taken_over(conn: sa.Connection, person_ids: set[str]) -> dict[str, str]:
    released = {
        r[0]: r[1]
        for r in conn.execute(
            sa.text(
                f"""DELETE FROM directory_admin_edits e
                   WHERE e.field = :included AND e.person_id = ANY(CAST(:ids AS text[]))
                     AND EXISTS ({_HOLDING_SOURCE})
                   RETURNING e.person_id, ({_HOLDING_SOURCE})"""
            ),
            {"included": HELD_FIELD, "ids": sorted(person_ids)},
        ).all()
    }
    if not released:
        return {}
    conn.execute(
        sa.text(
            f"""UPDATE org_sources SET
                 row_count = org_sources.row_count - gone.total,
                 matched_count = org_sources.matched_count - gone.matched,
                 unmatched_count = org_sources.unmatched_count - (gone.total - gone.matched)
               FROM (
                 SELECT count(*) AS total,
                        count(*) FILTER (
                          WHERE EXISTS (SELECT 1 FROM users u WHERE lower(u.email) = p.primary_email)
                        ) AS matched
                 FROM directory_people p
                 WHERE p.id = ANY(CAST(:ids AS text[]))
                   AND NOT EXISTS (SELECT 1 FROM directory_admin_edits e
                                   WHERE e.person_id = p.id AND e.{HOLDING_EDIT_SQL})
               ) AS gone
               WHERE org_sources.source = :source"""
        ),
        {"ids": sorted(released), "source": ADMIN_SOURCE},
    )
    from src.repositories.audit_pg import insert_audit_row

    for person_id, source in sorted(released.items()):
        insert_audit_row(
            conn,
            user_id=None,
            action="directory.review_include",
            resource="directory",
            params={"person_id": person_id, "included": False, "source": source},
        )
    return released


def recompute_departure(conn: sa.Connection, person_ids: set[str]) -> dict[str, str]:
    if not person_ids:
        return {}
    release_holds_taken_over(conn, person_ids)
    holdings = load_holdings(conn, person_ids)
    main_set = current_main(conn) is not None
    decided = {
        person_id: decision
        for person_id in sorted(person_ids)
        if (decision := decide(holdings.get(person_id, []), main_set=main_set)) is not None
    }
    if not decided:
        return {}
    rows = conn.execute(
        sa.text(
            """UPDATE directory_people p SET
                 status = d.status,
                 departed_at = CASE WHEN d.status = 'departed' THEN COALESCE(p.departed_at, now()) END
               FROM unnest(CAST(:ids AS text[]), CAST(:statuses AS text[])) AS d(id, status)
               WHERE p.id = d.id AND p.status IS DISTINCT FROM d.status
               RETURNING p.id, p.status, lower(p.primary_email)"""
        ),
        {"ids": list(decided), "statuses": list(decided.values())},
    ).all()
    left = []
    for person_id, status, email in sorted(rows, key=lambda r: r[2]):
        if status != "departed":
            continue
        holder = first_holder(holdings.get(person_id, []))
        left.append({"email": email, "kind": "left", "source": holder.source if holder else "directory_sync"})
    record(conn, left)
    from src.directory.unit_groups import sync_members

    sync_members(
        conn,
        (r[0] for r in rows if r[1] == "departed"),
        causes={entry["email"]: entry["source"] for entry in left},
    )
    return {r[0]: r[1] for r in rows}
