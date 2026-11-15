from __future__ import annotations

import json
from functools import partial
import logging
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any


from app.auth.directory_sync import retry
from app.auth.group_sources.google_client import GoogleDirectoryClient, GoogleNotFound, GoogleUnavailable
from src.directory.sync import (
    MISSING_SCOPE,
    ListedUser,
    Listing,
    ListingError,
    OrgProfile,
    ProfileGone,
    ProfileUnavailable,
    ReadResult,
    clean_profile,
)

logger = logging.getLogger(__name__)

SCOPE = MISSING_SCOPE["google"]
_FIELDS = "primaryEmail,name(fullName),orgUnitPath,organizations(title,department,primary),relations(value,type)"

_factory: Callable[[str], Any] | None = None
MAX_PAGES = 5000
PAGE_SIZE = 500


def set_service_factory(factory: Callable[[str], Any] | None) -> None:
    global _factory
    _factory = factory


def _build_client(subject: str, key: dict[str, Any], base_url: str | None) -> GoogleDirectoryClient:
    return GoogleDirectoryClient(subject, key, base_url=base_url)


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


def _text(value: Any) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def listed_from(raw: dict, *, deleted: bool = False) -> ListedUser:
    organization = _primary_organization(raw)
    name = raw.get("name")
    full_name = name.get("fullName") if isinstance(name, dict) else None
    primary = (_text(raw.get("primaryEmail")) or "").lower() or None
    aliases: dict[str, None] = {}
    for key in ("aliases", "nonEditableAliases"):
        for address in raw.get(key) or []:
            if isinstance(address, str) and address.strip().lower() != primary:
                aliases.setdefault(address.strip().lower())
    employee_id = None
    for external in raw.get("externalIds") or []:
        if isinstance(external, dict) and external.get("type") == "organization":
            employee_id = _text(external.get("value"))
            break
    manager = _manager(raw)
    if deleted:
        status = "deleted"
    elif raw.get("archived") is True:
        status = "disabled"
    elif raw.get("suspended") is True:
        status = "suspended"
    else:
        status = "active"
    unit = _unit_path(raw, organization)
    return ListedUser(
        external_id=str(raw["id"]),
        email=primary,
        name=_text(full_name),
        title=_text(organization.get("title")),
        unit_path=tuple(unit) if unit else None,
        manager_email=manager.strip().lower() if isinstance(manager, str) and manager.strip() else None,
        aliases=tuple(aliases),
        employee_id=employee_id,
        account_status=status,
        photo_etag=_text(raw.get("thumbnailPhotoEtag")),
    )


def _listing_error(exc: GoogleUnavailable) -> ListingError:
    scope = MISSING_SCOPE["google"] if exc.code == "scope_not_granted" else None
    return ListingError(exc.code, scope, exc.detail)


def _client() -> GoogleDirectoryClient:
    from app.auth.group_sources import google_config
    from src.directory.sync import source_settings

    cfg = google_config.load()
    key = google_config.service_account_key() if cfg.managed and cfg.enabled else None
    if not cfg.subject or key is None:
        raise ListingError("not_configured")
    return _build_client(cfg.subject, key, source_settings("google").base_url)


def _read_pages(
    client: GoogleDirectoryClient, extra: dict, deadline: float, sleep: Callable[[float], None], *, deleted: bool
) -> list[ListedUser]:
    users: list[ListedUser] = []
    token: str | None = None
    for _ in range(MAX_PAGES):
        params: dict[str, Any] = {"customer": "my_customer", "projection": "full", "maxResults": PAGE_SIZE, **extra}
        if token:
            params["pageToken"] = token
        rows, token = retry.call(partial(client.users_page, params), deadline=deadline, sleep=sleep)
        try:
            users.extend(listed_from(raw, deleted=deleted) for raw in rows)
        except (KeyError, TypeError) as exc:
            raise ListingError("bad_response") from exc
        if not token:
            return users
    raise ListingError("too_many_pages")


def list_users(
    cursor: str | None,
    *,
    force_full: bool = False,
    deadline: float,
    sleep: Callable[[float], None] = time.sleep,
) -> Listing:
    client = _client()
    try:
        try:
            current = _read_pages(client, {}, deadline, sleep, deleted=False)
        except GoogleUnavailable as exc:
            if exc.code != "page_token_expired":
                raise
            current = _read_pages(client, {}, deadline, sleep, deleted=False)
        removed = _read_pages(client, {"showDeleted": "true"}, deadline, sleep, deleted=True)
    except retry.OutOfTime as exc:
        if isinstance(exc.cause, GoogleUnavailable):
            raise _listing_error(exc.cause) from exc
        raise
    except GoogleUnavailable as exc:
        raise _listing_error(exc) from exc
    finally:
        client.close()
    seen = {u.external_id for u in current}
    users = current + [u for u in removed if u.external_id not in seen]
    return Listing(users=users, full=True, cursor=json.dumps({"at": datetime.now(UTC).isoformat()}))


def read_person(email: str) -> ListedUser | ProfileGone:
    client = _client()
    try:
        raw = client.get_user(email)
    except GoogleNotFound:
        return ProfileGone()
    except GoogleUnavailable as exc:
        raise _listing_error(exc) from exc
    finally:
        client.close()
    return listed_from(raw)


def read_photo(external_id: str, email: str):
    from app.auth.directory_sync import photos
    from app.auth.directory_sync.photos import _checked

    client = _client()
    try:
        raw = client.get_user(email, timeout=photos.VENDOR_TIMEOUT)
        url = _text(raw.get("thumbnailPhotoUrl"))
        if not url or not url.startswith("https://"):
            return None
        return _checked(*client.download(url, photos.MAX_BYTES, photos.VENDOR_TIMEOUT))
    except GoogleNotFound:
        return None
    except GoogleUnavailable as exc:
        raise _listing_error(exc) from exc
    finally:
        client.close()
