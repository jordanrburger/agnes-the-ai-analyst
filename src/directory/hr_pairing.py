from __future__ import annotations

import json
from datetime import date
from typing import Any

import sqlalchemy as sa

from src.directory.pairing import (
    Applied,
    _candidate,
    _holder,
    add_identity,
    canonical_email,
    email_holders,
    flag_unmatched,
    has_other_identity,
    may_set_primary_email,
    people_referring_to,
    primary_email,
    rename_email,
)
from src.directory.sources.hr import HrRow
from src.directory.unmatched import DUPLICATE_EMPLOYEE_ID, EMAIL_TAKEN, HR_PROVIDER_OF_KIND, NO_EMAIL

IDENTITY_KIND = HR_PROVIDER_OF_KIND


def hr_row_to_json(row: HrRow) -> dict[str, Any]:
    return {
        "key": row.key,
        "email": row.email,
        "name": row.name,
        "title": row.title,
        "unit_path": list(row.unit_path) if row.unit_path else None,
        "manager_ids": dict(row.manager_ids),
        "employee_id": row.employee_id,
        "status": row.status,
        "end_date": row.end_date.isoformat() if row.end_date else None,
        "external_ids": dict(row.external_ids),
        "present": sorted(row.present),
        "manager_email": row.manager_email,
        "aliases": list(row.aliases),
    }


def hr_row_from_profile(external_id: str, profile: dict[str, Any]) -> HrRow:
    held = profile.get("hr_row")
    if isinstance(held, dict):
        path = held.get("unit_path")
        return HrRow(
            key=held.get("key") or external_id,
            email=held.get("email"),
            name=held.get("name"),
            title=held.get("title"),
            unit_path=tuple(path) if path else None,
            manager_ids=dict(held.get("manager_ids") or {}),
            employee_id=held.get("employee_id"),
            status=held.get("status") or "active",
            end_date=date.fromisoformat(held["end_date"]) if held.get("end_date") else None,
            external_ids=dict(held.get("external_ids") or {}),
            present=frozenset(held.get("present") or ()),
            manager_email=held.get("manager_email"),
            aliases=tuple(held.get("aliases") or ()),
        )
    path = profile.get("unit_path")
    return HrRow(
        key=external_id,
        email=profile.get("email") or None,
        name=profile.get("name"),
        title=profile.get("title"),
        unit_path=tuple(path) if path else None,
        employee_id=profile.get("employee_id"),
        status="terminated" if profile.get("account_status") in ("deleted", "disabled") else "active",
        manager_email=profile.get("manager_email"),
        aliases=tuple(profile.get("aliases") or ()),
    )


def flag_row(
    conn: sa.Connection, source: str, row: HrRow, merged: dict[str, Any], reason: str, candidates: list[str]
) -> None:
    flag_unmatched(conn, source, row.key, merged, reason, candidates, extra={"hr_row": hr_row_to_json(row)})


def _merged(row: HrRow, manager_email: str | None) -> dict[str, Any]:
    return {
        "email": row.email,
        "name": row.name,
        "title": row.title,
        "unit_path": list(row.unit_path) if row.unit_path else None,
        "manager_external_id": next(iter(row.manager_ids.values()), None),
        "manager_email": manager_email,
        "aliases": list(row.aliases),
        "employee_id": row.employee_id,
        "account_status": "deleted" if row.status == "terminated" else "active",
    }


def pair_person(
    conn: sa.Connection, source: str, kind: str, row: HrRow, merged: dict[str, Any], *, linked: bool = False
) -> Applied:
    identity = IDENTITY_KIND[kind]
    person_id = _holder(conn, identity, row.key, source)
    if person_id is not None and not linked:
        linked = (
            conn.execute(
                sa.text(
                    "SELECT 1 FROM directory_unmatched WHERE source = :s AND external_id = :e "
                    "AND person_id IS NOT NULL LIMIT 1"
                ),
                {"s": source, "e": row.key},
            ).first()
            is not None
        )
    if person_id is not None and row.employee_id and not linked:
        owner = _holder(conn, "employee_id", row.employee_id)
        if owner is not None and owner != person_id:
            flag_row(conn, source, row, merged, DUPLICATE_EMPLOYEE_ID, [owner])
            return Applied("unmatched", reason=DUPLICATE_EMPLOYEE_ID)
    created = False
    renamed_from: str | None = None
    if person_id is None and row.employee_id:
        person_id = _holder(conn, "employee_id", row.employee_id)
        if person_id:
            if has_other_identity(conn, person_id, identity, row.key, source):
                flag_row(conn, source, row, merged, DUPLICATE_EMPLOYEE_ID, [person_id])
                return Applied("unmatched", reason=DUPLICATE_EMPLOYEE_ID)
    if person_id is None:
        if not merged["email"]:
            flag_row(conn, source, row, {**merged, "email": ""}, NO_EMAIL, [])
            return Applied("unmatched", reason=NO_EMAIL)
        person_id, reason, candidates = _candidate(conn, identity, row.key, merged, source)
        if reason:
            flag_row(conn, source, row, merged, reason, candidates)
            return Applied("unmatched", reason=reason)
        if person_id is None:
            from src.repositories.directory_pg import _person_for_email

            person_id = _person_for_email(conn, merged["email"])
            created = True
    if merged["email"]:
        current = primary_email(conn, person_id)
        if merged["email"] != current:
            others = email_holders(conn, [merged["email"]]).get(merged["email"], set()) - {person_id}
            if others and not linked:
                flag_row(conn, source, row, merged, EMAIL_TAKEN, sorted(others | {person_id}))
                return Applied("unmatched", reason=EMAIL_TAKEN)
            if linked or not may_set_primary_email(conn, person_id, source):
                if not others:
                    add_identity(conn, person_id, "alias", merged["email"], source)
            else:
                renamed_from = rename_email(conn, person_id, merged["email"])
    add_identity(conn, person_id, identity, row.key, source)
    if row.employee_id:
        add_identity(conn, person_id, "employee_id", row.employee_id, source)
    primary = primary_email(conn, person_id)
    taken = email_holders(conn, [a for a in merged["aliases"] if a and "@" in a and a != primary])
    for alias in merged["aliases"]:
        if alias and "@" in alias and alias != primary and not (taken.get(alias, set()) - {person_id}):
            add_identity(conn, person_id, "alias", alias, source)
    touched = {person_id}
    if renamed_from:
        touched |= people_referring_to(conn, renamed_from)
    return Applied("applied", person_id=person_id, created=created, renamed_from=renamed_from, touched=touched)


def resolve_manager(conn: sa.Connection, source: str, row: HrRow, batch: dict[str, str]) -> str | None:
    if row.manager_email:
        return canonical_email(conn, row.manager_email)
    for value in row.manager_ids.values():
        if value in batch:
            return batch[value]
        found = conn.execute(
            sa.text(
                "SELECT lower(r.email) FROM directory_source_rows r "
                "WHERE r.source = :s AND EXISTS (SELECT 1 FROM jsonb_each_text(r.external_ids) e WHERE e.value = :v) "
                "LIMIT 1"
            ),
            {"s": source, "v": value},
        ).first()
        if found:
            return found[0]
    return None


def write_source_row(conn: sa.Connection, source: str, person_id: str, row: HrRow, manager_email: str | None) -> None:
    primary = primary_email(conn, person_id)
    present = set(row.present)
    if not row.manager_ids and not row.manager_email:
        present.add("manager_email")
    elif manager_email is None:
        present.discard("manager_email")
    fields = {
        "unit": row.unit_path[-1] if row.unit_path else None,
        "unit_path": list(row.unit_path) if row.unit_path else None,
        "manager_email": manager_email,
        "title": row.title,
        "name": row.name,
    }
    ids = {"key": row.key, **row.external_ids}
    conn.execute(
        sa.text(
            "DELETE FROM directory_source_rows WHERE source = :s AND person_id <> :p AND external_ids ->> 'key' = :k"
        ),
        {"s": source, "p": person_id, "k": row.key},
    )
    conn.execute(
        sa.text(
            """INSERT INTO directory_source_rows
                 (source, person_id, email, fields, present_fields, generated_at, imported_at, external_ids,
                  employment_status, end_date)
               VALUES (:source, :person, :email, CAST(:fields AS jsonb), CAST(:present AS text[]), now(), now(),
                       CAST(:ids AS jsonb), :status, :end)
               ON CONFLICT (source, person_id) DO UPDATE SET
                 email = EXCLUDED.email, fields = EXCLUDED.fields, present_fields = EXCLUDED.present_fields,
                 generated_at = EXCLUDED.generated_at, imported_at = EXCLUDED.imported_at,
                 external_ids = EXCLUDED.external_ids, employment_status = EXCLUDED.employment_status,
                 end_date = EXCLUDED.end_date, removed_at = NULL"""
        ),
        {
            "source": source,
            "person": person_id,
            "email": primary,
            "fields": json.dumps(fields),
            "present": "{" + ",".join(sorted(present)) + "}",
            "ids": json.dumps(ids),
            "status": row.status,
            "end": row.end_date,
        },
    )
    conn.execute(
        sa.text("DELETE FROM directory_unmatched WHERE source = :s AND external_id = :e AND person_id IS NULL"),
        {"s": source, "e": row.key},
    )
