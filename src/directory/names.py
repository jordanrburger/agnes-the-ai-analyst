from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from src.user_identity import normalize_email


def display_name(account_name: Any, directory_name: Any) -> str | None:
    for value in (account_name, directory_name):
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def with_directory_names(refs: Iterable[dict[str, Any] | None]) -> None:
    pending = [r for r in refs if r and not display_name(r.get("name"), None) and normalize_email(r.get("email"))]
    if not pending:
        return
    from src.directory.resolve import directory_enabled
    from src.repositories import RequiresPostgresBackend, directory_repo

    if not directory_enabled():
        return
    try:
        names = directory_repo().names_by_email(sorted({normalize_email(r.get("email")) for r in pending}))
    except RequiresPostgresBackend:
        return
    for ref in pending:
        ref["name"] = display_name(None, names.get(normalize_email(ref.get("email"))))


def name_for_email(email: Any) -> str | None:
    normalized = normalize_email(email)
    if not normalized:
        return None
    ref: dict[str, Any] = {"email": normalized, "name": None}
    from src.repositories import users_repo

    account = users_repo().get_by_email_ci(normalized)
    ref["name"] = display_name(account.get("name") if account else None, None)
    with_directory_names([ref])
    return ref["name"] or normalized
