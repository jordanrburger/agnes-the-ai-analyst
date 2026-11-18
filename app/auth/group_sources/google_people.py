from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from functools import partial
from typing import Any

from app.auth.directory_sync import retry
from app.auth.group_sources.google_client import SCOPE, GoogleDirectoryClient, GoogleNotFound, GoogleUnavailable
from src.directory.sync import MISSING_SCOPE, ListedUser, Listing, ListingError, ProfileGone

MAX_PAGES = 5000
PAGE_SIZE = 500
KEYLESS_CUSTOM_ADDRESS = (
    "A custom address for Google needs a stored service-account key: without one, "
    "Agnes would send a Google access token to that address. Store the key, or remove the custom address."
)

_lock = threading.Lock()
_clients: dict[tuple, GoogleDirectoryClient] = {}


def _close_clients() -> None:
    for client in _clients.values():
        client.close()
    _clients.clear()


def reset_clients() -> None:
    with _lock:
        _close_clients()


def _build_client(
    subject: str, key: dict[str, Any] | None, base_url: str | None, credentials: Any | None = None
) -> GoogleDirectoryClient:
    return GoogleDirectoryClient(subject, key, base_url=base_url, credentials=credentials)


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


def _keyless_credentials(subject: str, sa_email: str) -> Any:
    from app.auth import group_sync

    try:
        return group_sync.keyless_credentials(subject, sa_email, SCOPE)
    except group_sync.GroupFetchUnavailable as exc:
        raise ListingError("not_configured", None, str(exc)) from exc


def _client() -> GoogleDirectoryClient:
    from app.auth import group_sync
    from app.auth.group_sources import google_config
    from src.directory.sync import source_settings

    cfg = google_config.load()
    if not cfg.enabled or not cfg.subject:
        raise ListingError("not_configured")
    try:
        subject, key, sa_email = group_sync.directory_settings()
    except group_sync.GroupFetchUnavailable as exc:
        raise ListingError("not_configured", None, str(exc)) from exc
    base_url = source_settings("google").base_url
    if key is None and base_url:
        raise ListingError("not_configured", None, KEYLESS_CUSTOM_ADDRESS)
    signer = (
        ("key", hashlib.sha256(json.dumps(key, sort_keys=True).encode()).hexdigest()[:16])
        if key is not None
        else ("service_account", sa_email)
    )
    cache_key = (subject, signer, base_url)
    with _lock:
        cached = _clients.get(cache_key)
    if cached is not None:
        return cached
    credentials = None if key is not None else _keyless_credentials(subject, sa_email)
    with _lock:
        client = _clients.get(cache_key)
        if client is None:
            _close_clients()
            client = _build_client(subject, key, base_url, credentials)
            _clients[cache_key] = client
        return client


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
    return listed_from(raw)


def read_for_group_sync(email: str) -> ListedUser | None:
    from app.auth.group_sources.google_config import MOCK_ENV

    if os.environ.get(MOCK_ENV) is not None:
        return None
    client = _client()
    try:
        raw = client.get_user(email)
    except GoogleNotFound:
        return None
    except GoogleUnavailable as exc:
        raise _listing_error(exc) from exc
    try:
        return listed_from(raw)
    except (KeyError, TypeError) as exc:
        raise ListingError("bad_response") from exc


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
