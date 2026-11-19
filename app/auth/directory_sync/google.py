from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from src.directory.sync import MISSING_SCOPE, OrgProfile, ProfileGone, ProfileUnavailable, ReadResult, clean_profile

logger = logging.getLogger(__name__)

SCOPE = MISSING_SCOPE["google"]
_FIELDS = "primaryEmail,name(fullName),orgUnitPath,organizations(title,department,primary),relations(value,type)"

_factory: Callable[[str], Any] | None = None


def set_service_factory(factory: Callable[[str], Any] | None) -> None:
    global _factory
    _factory = factory


def _service() -> Any | None:
    if _factory is not None:
        return _factory(SCOPE)
    from app.auth.group_sync import admin_directory_service

    return admin_directory_service(SCOPE)


def _status(exc: Exception) -> int | None:
    status = getattr(exc, "status_code", None)
    if status is None:
        status = getattr(getattr(exc, "resp", None), "status", None)
    try:
        return int(status) if status is not None else None
    except (TypeError, ValueError):
        return None


def _primary_organization(raw: dict) -> dict:
    organizations = [o for o in raw.get("organizations") or [] if isinstance(o, dict)]
    for organization in organizations:
        if organization.get("primary") is True:
            return organization
    return organizations[0] if organizations else {}


def _manager(raw: dict) -> str | None:
    for relation in raw.get("relations") or []:
        if isinstance(relation, dict) and relation.get("type") == "manager":
            value = relation.get("value")
            return value if isinstance(value, str) else None
    return None


def _unit_path(raw: dict, organization: dict) -> list[str] | None:
    org_unit = raw.get("orgUnitPath")
    if isinstance(org_unit, str):
        parts = [part for part in org_unit.split("/") if part.strip()]
        if parts:
            return parts
    department = organization.get("department")
    if isinstance(department, str) and department.strip():
        return [department]
    return None


def profile_from(raw: object, fallback_id: str) -> OrgProfile:
    record = raw if isinstance(raw, dict) else {}
    organization = _primary_organization(record)
    title = organization.get("title")
    name = record.get("name")
    full_name = name.get("fullName") if isinstance(name, dict) else None
    return clean_profile(
        str(record.get("primaryEmail") or fallback_id),
        unit_path=_unit_path(record, organization),
        manager=_manager(record),
        title=title if isinstance(title, str) else None,
        name=full_name if isinstance(full_name, str) else None,
    )


def read(user_id: str, email: str) -> ReadResult:
    try:
        from google.auth.exceptions import RefreshError
        from googleapiclient.errors import HttpError
    except ImportError:
        return ProfileUnavailable("not_configured")
    try:
        service = _service()
        if service is None:
            return ProfileUnavailable("not_configured")
        raw = service.users().get(userKey=email, projection="basic", fields=_FIELDS).execute()
    except HttpError as exc:
        status = _status(exc)
        if status == 404:
            return ProfileGone()
        if status == 403:
            return ProfileUnavailable("forbidden")
        return ProfileUnavailable("unavailable")
    except RefreshError as exc:
        if "unauthorized_client" in str(exc):
            return ProfileUnavailable("scope_not_granted", MISSING_SCOPE["google"])
        return ProfileUnavailable("unavailable")
    except Exception:  # noqa: BLE001 - fail-soft by design
        logger.warning("google directory sync: profile read failed for user %s", user_id)
        return ProfileUnavailable("unavailable")
    return profile_from(raw, email)
