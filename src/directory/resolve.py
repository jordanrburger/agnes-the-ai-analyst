from __future__ import annotations

from typing import Any

from src.directory.names import display_name
from src.directory.units import placed_unit, placed_units, unit_branches
from src.people.status import not_reported_by_email, status_fields
from src.repositories import RequiresPostgresBackend, directory_repo, users_repo
from src.user_identity import normalize_email

NOT_IN_DIRECTORY = "Not in the directory"

_PERSON_FIELDS = ("unit", "unit_path", "manager_email", "title", "source", "updated_at")


def directory_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("directory")) or bool(switch_value("people"))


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


def _person_view(
    email: str,
    attrs: dict[str, Any] | None,
    account: dict[str, Any] | None,
    stale: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    view: dict[str, Any] = {
        "email": email,
        "user_id": account.get("id") if account else None,
        "name": display_name(account.get("name") if account else None, (attrs or {}).get("name")),
        "in_directory": attrs is not None,
    }
    for field in _PERSON_FIELDS:
        view[field] = (attrs or {}).get(field)
    view["field_sources"] = _field_sources(attrs, display_name(account.get("name") if account else None, None))
    view.update(status_fields(account, (stale or {}).get(email)))
    return view


def _field_sources(attrs: dict[str, Any] | None, account_name: str | None) -> dict[str, str] | None:
    if not attrs or not attrs.get("source"):
        return None
    filled = attrs.get("filled_from") or {}
    sources = {
        field: str(filled.get(field) or attrs["source"])
        for field in ("unit", "manager_email", "title", "name")
        if attrs.get(field) or (field == "unit" and attrs.get("unit_path"))
    }
    if account_name:
        sources["name"] = "account"
    return sources


def _account(email: str) -> dict[str, Any] | None:
    return users_repo().get_by_email_ci(email)


def _accounts(emails: list[str]) -> dict[str, dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}
    for row in users_repo().list_by_emails_ci([e for e in emails if e]):
        found.setdefault(normalize_email(row.get("email")), row)
    return found


def person(email: str) -> dict[str, Any] | None:
    normalized = normalize_email(email)
    if not normalized:
        return None
    repo = directory_repo()
    attrs = repo.get(normalized)
    account = _account(normalized)
    if attrs is None and account is None:
        held = repo.resolve_person(normalized)
        primary = normalize_email(held["primary_email"]) if held else ""
        return person(primary) if primary and primary != normalized else None
    reports = repo.reports_of(normalized)
    manager_email = (attrs or {}).get("manager_email")
    stale = not_reported_by_email([normalized, manager_email or "", *(r["email"] for r in reports)])
    view = _person_view(normalized, attrs, account, stale)
    manager_email = view.get("manager_email")
    accounts = _accounts([manager_email or "", *(r["email"] for r in reports)])
    view["manager"] = (
        _person_view(manager_email, repo.get(manager_email), accounts.get(normalize_email(manager_email)), stale)
        if manager_email
        else None
    )
    view["reports"] = [_person_view(r["email"], r, accounts.get(normalize_email(r["email"])), stale) for r in reports]
    return view


PATH_SEPARATOR = "/"

_Row = tuple[dict[str, Any], list[str], int]


def _units_reaching(leaf: str) -> list[str]:
    reaching = {leaf}
    for path in directory_repo().branch_paths():
        for index, part in enumerate(path):
            if part == leaf:
                reaching.update(path[index:])
                break
    return sorted(reaching)


def _placements(attributes: dict[str, dict[str, Any]], skip: frozenset[str]) -> dict[str, list[str] | None]:
    if not skip:
        return placed_units(attributes)
    visible = (
        a.get("unit_path") for e, a in directory_repo().attributes_by_email().items() if normalize_email(e) not in skip
    )
    branches = unit_branches(visible)
    return {email: placed_unit(attrs, branches)[0] for email, attrs in attributes.items()}


def _branches(leaf: str, skip: frozenset[str]) -> dict[tuple[str, ...], list[_Row]]:
    found = directory_repo().attributes_for_unit(leaf, _units_reaching(leaf))
    attributes = {e: a for e, a in found.items() if normalize_email(e) not in skip}
    branches: dict[tuple[str, ...], list[_Row]] = {}
    for email, path in _placements(attributes, skip).items():
        if not path:
            continue
        for index, part in enumerate(path):
            if part == leaf:
                branches.setdefault(tuple(path[:index]), []).append((attributes[email], path, index))
    return branches


def members(unit_path: list[str], skip: frozenset[str] = frozenset()) -> list[_Row]:
    if not unit_path:
        return []
    return _branches(unit_path[-1], skip).get(tuple(unit_path[:-1]), [])


def _unit_view(leaf: str, parents: list[str], rows: list[_Row]) -> dict[str, Any]:
    direct = sorted((member for member, path, index in rows if index == len(path) - 1), key=lambda m: m["email"])
    sub_units = sorted({path[index + 1] for _member, path, index in rows if index + 1 < len(path)})
    stale = not_reported_by_email([m["email"] for m in direct])
    accounts = _accounts([m["email"] for m in direct])
    return {
        "unit": leaf,
        "unit_path": [*parents, leaf],
        "sub_units": sub_units,
        "member_count": len(rows),
        "direct_member_count": len(direct),
        "direct_members": [
            _person_view(m["email"], m, accounts.get(normalize_email(m["email"])), stale) for m in direct
        ],
    }


def _resolve(leaf: str, wanted_parents: list[str] | None, skip: frozenset[str]) -> dict[str, Any] | None:
    branches = _branches(leaf, skip)
    if wanted_parents is not None:
        rows = branches.get(tuple(wanted_parents))
        return _unit_view(leaf, wanted_parents, rows) if rows else None
    if len(branches) > 1:
        return {"ambiguous": [[*parents, leaf] for parents in sorted(branches)]}
    if branches:
        ((parents, rows),) = branches.items()
        return _unit_view(leaf, list(parents), rows)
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
