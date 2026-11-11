from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from src.user_identity import normalize_email


def display_name(account_name: Any, directory_name: Any) -> str | None:
    for value in (account_name, directory_name):
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def shown_name(email: str | None, account_name: Any, directory_name: Any) -> str:
    return display_name(account_name, directory_name) or (email or "")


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
