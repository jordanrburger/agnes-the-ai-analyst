from __future__ import annotations

from typing import Any

from src.directory import resolve
from src.directory.names import display_name
from src.people.place import person_ref
from src.people.search import accounts_preferring_active
from src.people.status import account_deactivated
from src.repositories import users_repo
from src.service_accounts import is_person
from src.user_identity import normalize_email


def accounts_for(emails: list[str]) -> dict[str, dict[str, Any]]:
    wanted = sorted({e for e in emails if e})
    if not wanted:
        return {}
    return accounts_preferring_active([u for u in users_repo().list_by_emails_ci(wanted) if is_person(u)])


def ref_for(attrs: dict[str, Any], accounts: dict[str, dict[str, Any]]) -> dict[str, Any]:
    email = normalize_email(attrs.get("email"))
    account = accounts.get(email)
    name = display_name(account.get("name") if account else None, attrs.get("name"))
    return person_ref(email, account.get("id") if account else None, name)


def lead_of(
    unit_path: list[str],
    members: list[tuple[dict[str, Any], list[str], int]] | None = None,
    skip: frozenset[str] = frozenset(),
) -> dict[str, Any] | None:
    rows = resolve.members(unit_path, skip) if members is None else members
    everyone = {normalize_email(attrs["email"]) for attrs, _path, _index in rows}
    direct = [attrs for attrs, path, index in rows if index == len(path) - 1]
    accounts = accounts_for([normalize_email(a["email"]) for a in direct])
    candidates = [
        a
        for a in direct
        if not account_deactivated(accounts.get(normalize_email(a["email"])))
        and normalize_email(a.get("manager_email")) not in everyone
    ]
    if not candidates:
        return None
    reports = {
        normalize_email(a["email"]): sum(
            1
            for attrs, _path, _index in rows
            if normalize_email(attrs.get("manager_email")) == normalize_email(a["email"])
        )
        for a in candidates
    }
    top = max(reports.values())
    best = sorted((a for a in candidates if reports[normalize_email(a["email"])] == top), key=lambda a: a["email"])
    if len(best) > 1:
        return {
            "person": None,
            "why": "Several people in the unit report to someone outside it and have equally many reports in it.",
            "candidates": [ref_for(a, accounts) for a in best],
        }
    ref = ref_for(best[0], accounts)
    if len(candidates) == 1:
        why = "Reports to someone outside the unit."
    else:
        why = f"Reports to someone outside the unit and has the most reports inside it ({top})."
    return {"person": ref, "why": why, "candidates": [ref]}
