from __future__ import annotations

from typing import Any

from sqlalchemy.exc import IntegrityError

from src.directory import scim
from src.directory.scim import ScimError
from src.directory.unmatched import DUPLICATE_EMPLOYEE_ID
from src.repositories.directory_scim_pg import ResourceGone, StaleResource

PATCH_ATTEMPTS = 5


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


def _store(
    source: str,
    scim_id: str,
    raw: dict[str, Any],
    *,
    existing: dict[str, Any] | None,
    expected_version: int | None = None,
) -> dict[str, Any]:
    hr, repo = _repos()
    raw = _clean(raw)
    clash_total, clash = repo.find(source, user_name=raw["userName"], count=2)
    if any(r["scim_id"] != scim_id for r in clash):
        raise ScimError(409, f"A user named {raw['userName']!r} already exists.", "uniqueness")
    row = scim.to_row(scim_id, raw)
    try:
        stored, reason = hr.scim_write(
            source,
            row,
            existing=existing is not None,
            external_id=raw.get("externalId"),
            user_name=raw["userName"],
            active=bool(raw.get("active", True)),
            raw=raw,
            expected_version=expected_version,
        )
    except ResourceGone as exc:
        raise _not_found(scim_id) from exc
    except IntegrityError as exc:
        raise ScimError(409, f"A user named {raw['userName']!r} already exists.", "uniqueness") from exc
    if stored is None:
        subject = "employee number" if reason == DUPLICATE_EMPLOYEE_ID else "email"
        raise ScimError(
            409,
            f"The {subject} of this user belongs to more than one person; an admin resolves it under Review > Unmatched.",
            "uniqueness",
        )
    return stored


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
    for _ in range(PATCH_ATTEMPTS):
        existing = get_user(source, scim_id)
        try:
            return _store(
                source,
                scim_id,
                scim.apply_patch(existing["raw"], body),
                existing=existing,
                expected_version=existing["meta_version"],
            )
        except StaleResource:
            continue
    raise ScimError(409, "The user keeps changing; try the patch again.", "mutability")


def delete_user(source: str, scim_id: str) -> None:
    hr, _ = _repos()
    get_user(source, scim_id)
    hr.scim_remove(source, scim_id)
