from __future__ import annotations

import json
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
    people_referring_to,
    primary_email,
    rename_email,
)
from src.directory.sources.hr import HrRow

IDENTITY_KIND = {"hris:workday": "workday", "hris:personio": "personio", "scim": "scim"}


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


def pair_person(conn: sa.Connection, source: str, kind: str, row: HrRow, merged: dict[str, Any]) -> Applied:
    identity = IDENTITY_KIND[kind]
    person_id = _holder(conn, identity, row.key)
    created = False
    renamed_from: str | None = None
    if person_id is None and row.employee_id:
        person_id = _holder(conn, "employee_id", row.employee_id)
        if person_id:
            bound = conn.execute(
                sa.text(
                    "SELECT 1 FROM directory_identities WHERE person_id = :p AND kind = :k AND lower(value) <> lower(:v)"
                ),
                {"p": person_id, "k": identity, "v": row.key},
            ).first()
            if bound:
                flag_unmatched(conn, source, row.key, merged, "duplicate_employee_id", [person_id])
                return Applied("unmatched", reason="duplicate_employee_id")
    if person_id is None:
        if not merged["email"]:
            flag_unmatched(conn, source, row.key, {**merged, "email": ""}, "no_email", [])
            return Applied("unmatched", reason="no_email")
        person_id, reason, candidates = _candidate(conn, identity, row.key, merged)
        if reason:
            flag_unmatched(conn, source, row.key, merged, reason, candidates)
            return Applied("unmatched", reason=reason)
        if person_id is None:
            from src.repositories.directory_pg import _person_for_email

            person_id = _person_for_email(conn, merged["email"])
            created = True
    if merged["email"]:
        current = primary_email(conn, person_id)
        if merged["email"] != current:
            others = email_holders(conn, [merged["email"]]).get(merged["email"], set()) - {person_id}
            if others:
                flag_unmatched(conn, source, row.key, merged, "email_taken", sorted(others | {person_id}))
                return Applied("unmatched", reason="email_taken")
            renamed_from = rename_email(conn, person_id, merged["email"])
    add_identity(conn, person_id, identity, row.key, source)
    if row.employee_id:
        add_identity(conn, person_id, "employee_id", row.employee_id, source)
    primary = primary_email(conn, person_id)
    for alias in merged["aliases"]:
        if alias and "@" in alias and alias != primary:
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
                  employment_status, start_date, end_date)
               VALUES (:source, :person, :email, CAST(:fields AS jsonb), CAST(:present AS text[]), now(), now(),
                       CAST(:ids AS jsonb), :status, :start, :end)
               ON CONFLICT (source, person_id) DO UPDATE SET
                 email = EXCLUDED.email, fields = EXCLUDED.fields, present_fields = EXCLUDED.present_fields,
                 generated_at = EXCLUDED.generated_at, imported_at = EXCLUDED.imported_at,
                 external_ids = EXCLUDED.external_ids, employment_status = EXCLUDED.employment_status,
                 start_date = EXCLUDED.start_date, end_date = EXCLUDED.end_date"""
        ),
        {
            "source": source,
            "person": person_id,
            "email": primary,
            "fields": json.dumps(fields),
            "present": "{" + ",".join(sorted(present)) + "}",
            "ids": json.dumps(ids),
            "status": row.status,
            "start": row.start_date,
            "end": row.end_date,
        },
    )
    conn.execute(
        sa.text("DELETE FROM directory_unmatched WHERE source = :s AND external_id = :e AND person_id IS NULL"),
        {"s": source, "e": row.key},
    )
