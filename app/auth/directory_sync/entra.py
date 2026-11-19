from __future__ import annotations

import hashlib
import json
import threading
import time
from functools import partial
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from app.auth.directory_sync import retry
from app.auth.group_sources import entra, entra_config
from app.auth.group_sources.entra_config import EntraConfig
from app.auth.group_sources.entra_client import (
    LIST_FIELDS,
    GraphClient,
    GraphDeltaExpired,
    GraphNotFound,
    GraphUnavailable,
)
from src.directory.sync import (
    MISSING_SCOPE,
    ListedUser,
    Listing,
    ListingError,
    ProfileGone,
    ProfileUnavailable,
    ReadResult,
    clean_profile,
)


_lock = threading.Lock()
_clients: dict[tuple, GraphClient] = {}
_built_with: list[object] = [None]


def _close_clients() -> None:
    for client in _clients.values():
        client.close()
    _clients.clear()


def reset_clients() -> None:
    with _lock:
        _close_clients()


def _directory_client(cfg: EntraConfig, secret: str) -> GraphClient:
    from src.directory.sync import source_settings

    endpoints = source_settings("entra")
    key = (
        cfg.tenant_id,
        cfg.client_id,
        hashlib.sha256(secret.encode()).hexdigest()[:16],
        endpoints.base_url,
        endpoints.login_url,
    )
    factory = entra._factory
    with _lock:
        if factory is not _built_with[0]:
            _close_clients()
            _built_with[0] = factory
        client = _clients.get(key)
        if client is None:
            _close_clients()
            build = factory or GraphClient
            client = build(cfg.tenant_id, cfg.client_id, secret)
            if endpoints.base_url or endpoints.login_url:
                client.set_endpoints(endpoints.base_url, endpoints.login_url)
            _clients[key] = client
        return client


def _object_id(client: GraphClient, user_id: str, email: str, tenant_id: str) -> str | ReadResult:
    from src.repositories import group_sync_state_repo

    state = group_sync_state_repo().get(user_id, entra.SOURCE) or {}
    if state.get("external_id") and state.get("external_tenant") == tenant_id:
        return str(state["external_id"])
    known = entra._oid_from_sign_in(user_id, tenant_id)
    if known:
        return known
    hits = client.find_by_login(email)
    if not hits:
        return ProfileGone()
    if len(hits) > 1:
        return ProfileUnavailable("ambiguous_login")
    return hits[0].id


def read(user_id: str, email: str) -> ReadResult:
    cfg = entra_config.load()
    secret = entra_config.client_secret() if cfg.enabled and cfg.complete else None
    if not secret:
        return ProfileUnavailable("not_configured")
    try:
        client = _directory_client(cfg, secret)
        object_id = _object_id(client, user_id, email, cfg.tenant_id)
        if not isinstance(object_id, str):
            return object_id
        try:
            profile = client.get_org_profile(object_id)
        except GraphNotFound:
            return ProfileGone()
    except GraphUnavailable as exc:
        return ProfileUnavailable(exc.code, MISSING_SCOPE["entra"] if exc.code == "permission_missing" else None)
    if not profile.account_enabled:
        return ProfileGone()
    return clean_profile(
        profile.id,
        unit_path=[profile.department] if profile.department else None,
        manager=profile.manager_mail or profile.manager_upn,
        title=profile.job_title,
        name=profile.display_name,
    )


def _text(value: Any) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _manager_ref(item: dict) -> tuple[bool, str | None, str | None]:
    for key in ("manager@delta", "manager"):
        if key not in item:
            continue
        ref = item[key]
        if isinstance(ref, list):
            ref = next((e for e in ref if isinstance(e, dict) and "@removed" not in e), None)
            if ref is None:
                return True, None, None
        if isinstance(ref, dict):
            if "@removed" in ref:
                return True, None, None
            mail = _text(ref.get("mail")) or _text(ref.get("userPrincipalName"))
            return True, _text(ref.get("id")), mail.lower() if mail else None
        if isinstance(ref, str):
            return True, ref, None
        return True, None, None
    return False, None, None


ALIAS_ATTRIBUTES = ("proxyAddresses", "otherMails", "userPrincipalName")


def _aliases(item: dict, primary: str | None) -> tuple[str, ...]:
    found: dict[str, None] = {}
    for address in item.get("proxyAddresses") or []:
        if isinstance(address, str) and address.lower().startswith("smtp:"):
            found.setdefault(address[5:].strip().lower())
    for address in item.get("otherMails") or []:
        if isinstance(address, str):
            found.setdefault(address.strip().lower())
    upn = _text(item.get("userPrincipalName"))
    if upn and "@" in upn:
        found.setdefault(upn.lower())
    return tuple(a for a in found if a and a != primary and "@" in a)


def listed_from(item: dict, *, full: bool = False) -> ListedUser:
    external_id = str(item["id"])
    removed = item.get("@removed")
    if isinstance(removed, dict):
        return ListedUser(
            external_id=external_id,
            present=frozenset({"status"}),
            account_status="deleted",
            removed=str(removed.get("reason") or "deleted"),
        )
    present: set[str] = set()
    mail = _text(item.get("mail"))
    if mail is None and full:
        mail = _text(item.get("userPrincipalName"))
    primary = mail.lower() if mail else None
    if primary:
        present.add("email")
    if "displayName" in item:
        present.add("name")
    if "jobTitle" in item:
        present.add("title")
    if "department" in item:
        present.add("unit")
    held_attributes = [a for a in ALIAS_ATTRIBUTES if a in item]
    if held_attributes:
        present.add("aliases" if full or len(held_attributes) == len(ALIAS_ATTRIBUTES) else "aliases_add")
    if "employeeId" in item:
        present.add("employee_id")
    if "accountEnabled" in item:
        present.add("status")
    manager_present, manager_id, manager_mail = _manager_ref(item)
    if manager_present:
        present.add("manager")
    department = _text(item.get("department"))
    return ListedUser(
        external_id=external_id,
        email=primary,
        present=frozenset(present),
        name=_text(item.get("displayName")),
        title=_text(item.get("jobTitle")),
        unit_path=(department,) if department else None,
        manager_external_id=manager_id,
        manager_email=manager_mail if not manager_id else None,
        aliases=_aliases(item, primary),
        employee_id=_text(item.get("employeeId")),
        account_status="disabled" if item.get("accountEnabled") is False else "active",
    )


def _listing_error(exc: GraphUnavailable) -> ListingError:
    scope = MISSING_SCOPE["entra"] if exc.code == "permission_missing" else None
    return ListingError(exc.code, scope, exc.detail)


def _client() -> GraphClient:
    cfg = entra_config.load()
    secret = entra_config.client_secret() if cfg.enabled and cfg.complete else None
    if not secret:
        raise ListingError("not_configured")
    return _directory_client(cfg, secret)


MAX_PAGES = 5000
FULL_EVERY = timedelta(hours=24)


def _read_all(
    client: GraphClient, link: str | None, deadline: float, sleep: Callable[[float], None]
) -> tuple[list[ListedUser], str]:
    users: list[ListedUser] = []
    url, params = (link, None) if link else (client.delta_url(), {"$select": LIST_FIELDS})
    for _ in range(MAX_PAGES):
        page = retry.call(partial(client.delta_page, url, params), deadline=deadline, sleep=sleep)
        users.extend(listed_from(item, full=link is None) for item in page.items)
        if page.next_link:
            url, params = page.next_link, None
            continue
        if not page.delta_link:
            raise ListingError("bad_response")
        return users, page.delta_link
    raise ListingError("too_many_pages")


def list_users(
    cursor: str | None,
    *,
    force_full: bool = False,
    deadline: float,
    sleep: Callable[[float], None] = time.sleep,
) -> Listing:
    client = _client()
    state = json.loads(cursor) if cursor else {}
    now = datetime.now(UTC)
    full_at = state.get("full_at")
    link = None if force_full else state.get("delta")
    if link is not None:
        try:
            if not full_at or now - datetime.fromisoformat(full_at) >= FULL_EVERY:
                link = None
        except ValueError:
            link = None
    if link is not None:
        try:
            client.check_delta_link(link)
        except GraphUnavailable:
            link = None
    full = link is None
    try:
        try:
            users, new_link = _read_all(client, link, deadline, sleep)
        except GraphDeltaExpired:
            if link is None:
                raise ListingError("bad_response") from None
            full = True
            users, new_link = _read_all(client, None, deadline, sleep)
    except GraphUnavailable as exc:
        raise _listing_error(exc) from exc
    next_state = {"delta": new_link, "full_at": now.isoformat() if full else full_at, "at": now.isoformat()}
    return Listing(users=users, full=full, cursor=json.dumps(next_state))


def read_person(email: str, external_id: str | None = None) -> ListedUser | ProfileGone:
    client = _client()
    try:
        if external_id:
            object_id = external_id
        else:
            hits = client.find_by_login(email)
            if not hits:
                return ProfileGone()
            if len(hits) > 1:
                raise ListingError("ambiguous_login")
            object_id = hits[0].id
        item = client.get_listing_record(object_id)
    except GraphNotFound:
        return ProfileGone()
    except GraphUnavailable as exc:
        raise _listing_error(exc) from exc
    return listed_from(item, full=True)


def read_photo(external_id: str, email: str):
    from app.auth.directory_sync import photos
    from app.auth.directory_sync.photos import _checked

    client = _client()
    try:
        found = client.get_photo(external_id, photos.MAX_BYTES, photos.VENDOR_TIMEOUT)
    except GraphUnavailable as exc:
        raise _listing_error(exc) from exc
    return _checked(*found) if found else None
