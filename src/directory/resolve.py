from __future__ import annotations

from typing import Any

from src.repositories import RequiresPostgresBackend, directory_repo, users_repo
from src.user_identity import normalize_email

NOT_IN_DIRECTORY = "Not in the directory"

_PERSON_FIELDS = ("unit", "unit_path", "manager_email", "title", "source", "updated_at")


def directory_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("directory"))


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
    view["field_sources"] = _field_sources(attrs)
    return view


def _field_sources(attrs: dict[str, Any] | None) -> dict[str, str] | None:
    if not attrs or not attrs.get("source"):
        return None
    filled = attrs.get("filled_from") or {}
    return {
        field: str(filled.get(field) or attrs["source"])
        for field in ("unit", "manager_email", "title")
        if attrs.get(field) or (field == "unit" and attrs.get("unit_path"))
    }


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

_Row = tuple[dict[str, Any], list[str], int]


def _candidates(
    members: list[dict[str, Any]], leaf: str
) -> tuple[dict[tuple[str, ...], list[_Row]], list[dict[str, Any]]]:
    branches: dict[tuple[str, ...], list[_Row]] = {}
    unplaced: list[dict[str, Any]] = []
    for member in members:
        path = list(member.get("unit_path") or [])
        if not path:
            if member.get("unit") == leaf:
                unplaced.append(member)
            continue
        for index, part in enumerate(path):
            if part == leaf:
                branches.setdefault(tuple(path[:index]), []).append((member, path, index))
    return branches, unplaced


def _unit_view(leaf: str, parents: list[str], rows: list[_Row], unplaced: list[dict[str, Any]]) -> dict[str, Any]:
    direct = [member for member, path, index in rows if index == len(path) - 1] + unplaced
    sub_units = sorted({path[index + 1] for _member, path, index in rows if index + 1 < len(path)})
    return {
        "unit": leaf,
        "unit_path": [*parents, leaf],
        "sub_units": sub_units,
        "member_count": len(rows) + len(unplaced),
        "members": [_person_view(m["email"], m, _account(m["email"])) for m in direct],
    }


def _resolve(leaf: str, wanted_parents: list[str] | None, skip: frozenset[str]) -> dict[str, Any] | None:
    members = [m for m in directory_repo().members_of_unit(leaf) if normalize_email(m.get("email")) not in skip]
    branches, unplaced = _candidates(members, leaf)
    if wanted_parents is not None:
        rows = branches.get(tuple(wanted_parents))
        return _unit_view(leaf, wanted_parents, rows, []) if rows else None
    if len(branches) > 1:
        return {"ambiguous": [[*parents, leaf] for parents in sorted(branches)]}
    if branches:
        ((parents, rows),) = branches.items()
        return _unit_view(leaf, list(parents), rows, unplaced)
    if unplaced:
        return _unit_view(leaf, [], [], unplaced)
    return None


def unit(name: str, skip: frozenset[str] = frozenset()) -> dict[str, Any] | None:
    literal = (name or "").strip()
    if not literal:
        return None
    found = _resolve(literal, None, skip)
    if found is not None or PATH_SEPARATOR not in literal:
        return found
    parts = [p.strip() for p in literal.split(PATH_SEPARATOR) if p.strip()]
    if len(parts) < 2:
        return None
    return _resolve(parts[-1], parts[:-1], skip)
