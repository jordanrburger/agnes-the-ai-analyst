from __future__ import annotations

from typing import Any

from src.repositories import RequiresPostgresBackend, directory_repo, users_repo
from src.user_identity import normalize_email

NOT_IN_DIRECTORY = "Not in the directory"

_PERSON_FIELDS = ("unit", "unit_path", "manager_email", "title", "source", "updated_at")


def directory_available() -> bool:
    try:
        return directory_repo().has_any_source()
    except RequiresPostgresBackend:
        return False


def attributes_for_users(users: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    emails = {normalize_email(u.get("email")): u["id"] for u in users if normalize_email(u.get("email"))}
    if not emails:
        return {}
    found = directory_repo().attributes_by_email(list(emails))
    return {emails[email]: attrs for email, attrs in found.items()}


def unit_for(users: list[dict[str, Any]]) -> dict[str, str]:
    attributes = attributes_for_users(users)
    return {u["id"]: (attributes.get(u["id"]) or {}).get("unit") or NOT_IN_DIRECTORY for u in users}


def _person_view(email: str, attrs: dict[str, Any] | None, account: dict[str, Any] | None) -> dict[str, Any]:
    view: dict[str, Any] = {
        "email": email,
        "user_id": account.get("id") if account else None,
        "name": account.get("name") if account else None,
        "in_directory": attrs is not None,
    }
    for field in _PERSON_FIELDS:
        view[field] = (attrs or {}).get(field)
    return view


def _account(email: str) -> dict[str, Any] | None:
    return users_repo().get_by_email_ci(email)


def person(email: str) -> dict[str, Any] | None:
    normalized = normalize_email(email)
    if not normalized:
        return None
    repo = directory_repo()
    attrs = repo.get(normalized)
    account = _account(normalized)
    if attrs is None and account is None:
        return None
    view = _person_view(normalized, attrs, account)
    manager_email = view.get("manager_email")
    view["manager"] = (
        _person_view(manager_email, repo.get(manager_email), _account(manager_email)) if manager_email else None
    )
    view["reports"] = [_person_view(r["email"], r, _account(r["email"])) for r in repo.reports_of(normalized)]
    return view


def unit(name: str) -> dict[str, Any] | None:
    wanted = (name or "").strip()
    if not wanted:
        return None
    members = directory_repo().members_of_unit(wanted)
    if not members:
        return None
    direct = [m for m in members if m.get("unit") == wanted]
    sub_units = sorted(
        {
            path[path.index(wanted) + 1]
            for m in members
            for path in [m.get("unit_path") or []]
            if wanted in path and path.index(wanted) + 1 < len(path)
        }
    )
    parents = next(
        (path[: path.index(wanted)] for m in members for path in [m.get("unit_path") or []] if wanted in path), []
    )
    return {
        "unit": wanted,
        "unit_path": [*parents, wanted],
        "sub_units": sub_units,
        "member_count": len(members),
        "members": [_person_view(m["email"], m, _account(m["email"])) for m in direct],
    }
