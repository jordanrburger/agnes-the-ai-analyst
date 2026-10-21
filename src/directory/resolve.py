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


def _oldest_first(users: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(users, key=lambda u: (u.get("created_at") is None, str(u.get("created_at") or ""), u["id"]))


def attributes_for_users(users: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    emails: dict[str, str] = {}
    for u in _oldest_first(users):
        email = normalize_email(u.get("email"))
        if email:
            emails.setdefault(email, u["id"])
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


PATH_SEPARATOR = "/"


def _path_of(member: dict[str, Any], leaf: str) -> tuple[list[str], int]:
    path = list(member.get("unit_path") or ([member["unit"]] if member.get("unit") else []))
    return path, (path.index(leaf) if leaf in path else len(path) - 1)


def unit(name: str) -> dict[str, Any] | None:
    parts = [p.strip() for p in (name or "").split(PATH_SEPARATOR) if p.strip()]
    if not parts:
        return None
    leaf = parts[-1]
    wanted_parents = parts[:-1] if len(parts) > 1 else None
    branches: dict[tuple[str, ...], list[tuple[dict[str, Any], list[str], int]]] = {}
    unplaced: list[tuple[dict[str, Any], list[str], int]] = []
    for member in directory_repo().members_of_unit(leaf):
        path, index = _path_of(member, leaf)
        if member.get("unit_path"):
            branches.setdefault(tuple(path[:index]), []).append((member, path, index))
        else:
            unplaced.append((member, path, index))
    if wanted_parents is not None:
        branches = {parents: rows for parents, rows in branches.items() if list(parents) == wanted_parents}
    if len(branches) > 1:
        return {"ambiguous": [[*parents, leaf] for parents in sorted(branches)]}
    if branches:
        (parents, rows), *_ = branches.items()
        rows = [*rows, *unplaced]
    elif unplaced and not wanted_parents:
        parents, rows = (), unplaced
    else:
        return None
    direct = [member for member, path, index in rows if index == len(path) - 1]
    sub_units = sorted({path[index + 1] for _member, path, index in rows if index + 1 < len(path)})
    return {
        "unit": leaf,
        "unit_path": [*parents, leaf],
        "sub_units": sub_units,
        "member_count": len(rows),
        "members": [_person_view(m["email"], m, _account(m["email"])) for m in direct],
    }
