from __future__ import annotations

import re
from collections.abc import Callable, Iterable

from src.repositories import client_sessions_repo
from src.repositories.users import fold_text

HINT_FIELDS = ("hint_user_email", "hint_agnes_user")
CONTRACTOR_PREFIX = "c_"
_SEPARATORS = re.compile(r"[._+\-\s]+")
_NAME_FOLD = str.maketrans({"đ": "d", "ı": "i", "ł": "l", "ø": "o"})


def fold_name(text: str | None) -> str:
    return fold_text(text).translate(_NAME_FOLD)


def assign_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("telemetry_identity_assign"))


def _split(email: str) -> tuple[str, str]:
    local, _, domain = email.rpartition("@")
    return local, domain


def contractor_email(email: str) -> str | None:
    local, domain = _split(email)
    if local.startswith(CONTRACTOR_PREFIX) and len(local) > len(CONTRACTOR_PREFIX) and domain:
        return f"{local[len(CONTRACTOR_PREFIX) :]}@{domain}"
    return None


def email_name_parts(email: str) -> tuple[str, ...] | None:
    local, _ = _split(email)
    parts = [re.sub(r"\d+", "", part) for part in _SEPARATORS.split(fold_name(local))]
    parts = [part for part in parts if len(part) > 1]
    return tuple(sorted(parts)) if len(parts) > 1 and all(part.isalpha() for part in parts) else None


def account_name_parts(name: str | None) -> tuple[str, ...] | None:
    parts = [part for part in _SEPARATORS.split(fold_name(name).strip()) if part]
    return tuple(sorted(parts)) if len(parts) > 1 else None


def _hints(row: dict) -> list[str]:
    return [str(row[field]).strip().lower() for field in HINT_FIELDS if row.get(field)]


def lookup_terms(rows: Iterable[dict]) -> tuple[list[str], bool]:
    emails: set[str] = set()
    named = False
    for row in rows:
        for hint in _hints(row):
            emails.add(hint)
            contractor = contractor_email(hint)
            if contractor:
                emails.add(contractor)
            named = named or email_name_parts(hint) is not None
    return sorted(emails), named


def _same_email(email: str, accounts: list[dict]) -> set[str]:
    return {a["id"] for a in accounts if (a.get("email") or "").lower() == email}


def _contractor_match(hint: str, accounts: list[dict]) -> set[str]:
    target = contractor_email(hint)
    return _same_email(target, accounts) if target else set()


def _same_name(hint: str, accounts: list[dict]) -> set[str]:
    parts = email_name_parts(hint)
    return {a["id"] for a in accounts if a["parts"] == parts} if parts else set()


RULES: tuple[tuple[str, str, Callable[[str, list[dict]], set[str]]], ...] = (
    ("email", "high", _same_email),
    ("contractor", "high", _contractor_match),
    ("name", "low", _same_name),
)


def suggest(row: dict, accounts: list[dict]) -> dict | None:
    hints = _hints(row)
    by_id = {a["id"]: a for a in accounts}
    for rule, confidence, match in RULES:
        found = set().union(*(match(hint, accounts) for hint in hints))
        if len(found) > 1:
            return None
        if found:
            account = by_id[found.pop()]
            return {
                "user_id": account["id"],
                "email": account["email"],
                "name": account.get("name"),
                "reason": rule,
                "confidence": confidence,
            }
    return None


def add_suggestions(rows: list[dict]) -> None:
    emails, named = lookup_terms(rows) if assign_enabled() else ([], False)
    accounts = client_sessions_repo().hint_accounts(emails, named=named)
    for account in accounts:
        account["parts"] = account_name_parts(account.get("name"))
    for row in rows:
        row["suggestion"] = suggest(row, accounts)
