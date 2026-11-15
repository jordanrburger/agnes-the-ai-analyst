from __future__ import annotations

from typing import Any

from src.directory import scim
from src.directory.scim import ScimError
from src.repositories.directory_scim_pg import DuplicateUserName


def _repos():
    from src.repositories import directory_hr_repo, directory_scim_repo

    return directory_hr_repo(), directory_scim_repo()


def _not_found(scim_id: str) -> ScimError:
    return ScimError(404, f"User {scim_id} not found.")


def _clean(raw: dict[str, Any]) -> dict[str, Any]:
    if not raw.get("userName"):
        raise ScimError(400, "userName is required.", "invalidValue")
    if scim.primary_email(raw) is None:
        raise ScimError(400, "The user needs an email address: send emails or an email as userName.", "invalidValue")
    return raw


def _store(source: str, scim_id: str, raw: dict[str, Any], *, existing: dict[str, Any] | None) -> dict[str, Any]:
    hr, repo = _repos()
    raw = _clean(raw)
    clash_total, clash = repo.find(source, user_name=raw["userName"], count=2)
    if any(r["scim_id"] != scim_id for r in clash):
        raise ScimError(409, f"A user named {raw['userName']!r} already exists.", "uniqueness")
    row = scim.to_row(scim_id, raw)
    applied = hr.apply_rows(source, "scim", [row])
    person_id = applied["people"].get(row.key)
    if person_id is None:
        raise ScimError(
            409,
            "The email of this user belongs to more than one person; an admin resolves it under Review > Unmatched.",
            "uniqueness",
        )
    fields = {
        "external_id": raw.get("externalId"),
        "user_name": raw["userName"],
        "active": bool(raw.get("active", True)),
        "raw": raw,
    }
    try:
        if existing is None:
            return repo.insert(source, scim_id, person_id, **fields)
        return repo.update(source, scim_id, person_id, **fields)
    except DuplicateUserName as exc:
        if existing is None:
            hr.remove_person_row(source, person_id, scim_id)
        raise ScimError(409, f"A user named {raw['userName']!r} already exists.", "uniqueness") from exc


def get_user(source: str, scim_id: str) -> dict[str, Any]:
    _, repo = _repos()
    found = repo.get(source, scim_id)
    if found is None:
        raise _not_found(scim_id)
    return found


def list_users(source: str, expression: str | None, start: int, count: int) -> tuple[int, list[dict[str, Any]]]:
    clauses = scim.parse_filter(expression)
    _, repo = _repos()
    return repo.find(
        source,
        user_name=clauses.get("username"),
        external_id=clauses.get("externalid"),
        scim_id=clauses.get("id"),
        start=start,
        count=count,
    )


def create_user(source: str, body: Any) -> dict[str, Any]:
    return _store(source, scim.new_id(), scim.normalise(body), existing=None)


def replace_user(source: str, scim_id: str, body: Any) -> dict[str, Any]:
    existing = get_user(source, scim_id)
    return _store(source, scim_id, scim.normalise(body), existing=existing)


def patch_user(source: str, scim_id: str, body: Any) -> dict[str, Any]:
    existing = get_user(source, scim_id)
    return _store(source, scim_id, scim.apply_patch(existing["raw"], body), existing=existing)


def delete_user(source: str, scim_id: str) -> None:
    hr, repo = _repos()
    existing = get_user(source, scim_id)
    repo.delete(source, scim_id)
    hr.remove_person_row(source, existing["person_id"], scim_id)
