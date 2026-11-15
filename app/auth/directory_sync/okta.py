from __future__ import annotations

import json
from functools import partial
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from app.auth.directory_sync import retry
from app.auth.group_sources import okta, okta_config, okta_keys
from app.auth.group_sources.okta_client import OktaClient, OktaNotFound, OktaProfile, OktaUnavailable
from app.auth.group_sources.okta_config import OktaConfig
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

OVERLAP = timedelta(minutes=5)
FULL_EVERY = timedelta(hours=24)
EPOCH = "1970-01-01T00:00:00.000Z"
MAX_PAGES = 5000
STATUS_MAP = {"SUSPENDED": "suspended", "DEPROVISIONED": "disabled"}

_lock = threading.Lock()
_clients: dict[tuple, OktaClient] = {}
_built_with: list[object] = [None]


def _close_clients() -> None:
    for client in _clients.values():
        client.close()
    _clients.clear()


def reset_clients() -> None:
    with _lock:
        _close_clients()


def _profile_client(cfg: OktaConfig, signing_key: str) -> OktaClient:
    if not cfg.group_centric:
        return okta._client(cfg, signing_key)
    from src.directory.sync import source_settings

    base_url = source_settings("okta").base_url
    key = (cfg.domain, cfg.client_id, okta_keys.public_jwk(signing_key)["kid"], base_url)
    factory = okta._factory
    with _lock:
        if factory is not _built_with[0]:
            _close_clients()
            _built_with[0] = factory
        client = _clients.get(key)
        if client is None:
            _close_clients()
            build = factory or OktaClient
            client = build(cfg.domain, cfg.client_id, signing_key)
            if base_url:
                client.set_base_url(base_url)
            _clients[key] = client
        return client


def _okta_id(client: OktaClient, user_id: str, email: str, domain: str) -> str | ReadResult:
    from src.repositories import group_sync_state_repo

    state = group_sync_state_repo().get(user_id, okta.SOURCE) or {}
    if state.get("external_id") and state.get("external_tenant") == domain:
        return str(state["external_id"])
    hits = client.find_by_login(email)
    if not hits:
        return ProfileGone()
    if len(hits) > 1:
        return ProfileUnavailable("ambiguous_login")
    return hits[0].id


def _manager(client: OktaClient, profile: OktaProfile) -> str | None:
    if "@" in profile.manager_id:
        return profile.manager_id
    if profile.manager_id:
        try:
            boss = client.get_profile(profile.manager_id)
        except OktaNotFound:
            return None
        return boss.email or boss.login or None
    if "@" in profile.manager:
        return profile.manager
    return None


def read(user_id: str, email: str) -> ReadResult:
    cfg = okta_config.load()
    signing_key = okta_config.signing_key_pem() if cfg.enabled and cfg.complete else None
    if not signing_key:
        return ProfileUnavailable("not_configured")
    try:
        client = _profile_client(cfg, signing_key)
        okta_id = _okta_id(client, user_id, email, cfg.domain)
        if not isinstance(okta_id, str):
            return okta_id
        try:
            profile = client.get_profile(okta_id)
        except OktaNotFound:
            return ProfileGone()
        if profile.status in okta.GONE_STATUSES:
            return ProfileGone()
        manager = _manager(client, profile)
    except OktaUnavailable as exc:
        return ProfileUnavailable(exc.code, MISSING_SCOPE["okta"] if exc.code == "scope_not_granted" else None)
    return clean_profile(
        profile.id,
        unit_path=[profile.department] if profile.department else None,
        manager=manager,
        title=profile.title,
        name=profile.display_name,
    )


def _stamp(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z"


def _text(profile: dict, key: str) -> str | None:
    value = profile.get(key)
    return value.strip() if isinstance(value, str) and value.strip() else None


def listed_from(raw: dict) -> ListedUser:
    profile = raw.get("profile") if isinstance(raw.get("profile"), dict) else {}
    login, mail = _text(profile, "login"), _text(profile, "email")
    primary = (mail or login or "").lower() or None
    aliases: dict[str, None] = {}
    for address in (_text(profile, "secondEmail"), login):
        if address and "@" in address and address.lower() != primary:
            aliases.setdefault(address.lower())
    name = _text(profile, "displayName") or " ".join(
        p for p in (_text(profile, "firstName"), _text(profile, "lastName")) if p
    )
    department = _text(profile, "department")
    manager_id = _text(profile, "managerId")
    manager_mail = None
    if manager_id and "@" in manager_id:
        manager_id, manager_mail = None, manager_id.lower()
    elif not manager_id:
        manager = _text(profile, "manager")
        manager_mail = manager.lower() if manager and "@" in manager else None
    return ListedUser(
        external_id=str(raw["id"]),
        email=primary,
        name=name or None,
        title=_text(profile, "title"),
        unit_path=(department,) if department else None,
        manager_external_id=manager_id,
        manager_email=manager_mail,
        aliases=tuple(aliases),
        employee_id=_text(profile, "employeeNumber"),
        account_status=STATUS_MAP.get(str(raw.get("status") or "").upper(), "active"),
    )


def _listing_error(exc: OktaUnavailable) -> ListingError:
    scope = MISSING_SCOPE["okta"] if exc.code == "scope_not_granted" else None
    return ListingError(exc.code, scope, exc.detail)


def _client() -> OktaClient:
    cfg = okta_config.load()
    signing_key = okta_config.signing_key_pem() if cfg.enabled and cfg.complete else None
    if not signing_key:
        raise ListingError("not_configured")
    return _profile_client(cfg, signing_key)


def _read_all(client: OktaClient, search: str, deadline: float, sleep: Callable[[float], None]) -> list[ListedUser]:
    params: dict[str, Any] = {"limit": "200", "search": search}
    users: list[ListedUser] = []
    for _ in range(MAX_PAGES):
        rows, nxt = retry.call(partial(client.users_page, params), deadline=deadline, sleep=sleep)
        try:
            users.extend(listed_from(raw) for raw in rows)
        except (KeyError, TypeError) as exc:
            raise ListingError("bad_response") from exc
        if nxt is None:
            return users
        params = {**nxt}
    raise ListingError("too_many_pages")


def list_users(
    cursor: str | None,
    *,
    force_full: bool = False,
    deadline: float,
    sleep: Callable[[float], None] = time.sleep,
) -> Listing:
    client = _client()
    now = datetime.now(UTC)
    state = json.loads(cursor) if cursor else {}
    since, full_at = state.get("since"), state.get("full_at")
    due_full = True
    if not force_full and since and full_at:
        try:
            due_full = now - datetime.fromisoformat(full_at) >= FULL_EVERY
        except ValueError:
            due_full = True
    search = "lastUpdated gt " + json.dumps(EPOCH if due_full else since)
    try:
        users = _read_all(client, search, deadline, sleep)
    except retry.OutOfTime as exc:
        if isinstance(exc.cause, OktaUnavailable):
            raise _listing_error(exc.cause) from exc
        raise
    except OktaUnavailable as exc:
        raise _listing_error(exc) from exc
    next_state = {
        "since": _stamp(now - OVERLAP),
        "full_at": now.isoformat() if due_full else full_at,
        "at": now.isoformat(),
    }
    return Listing(users=users, full=due_full, cursor=json.dumps(next_state))


def read_person(email: str) -> ListedUser | ProfileGone:
    client = _client()
    try:
        hits = client.find_by_login(email)
        if not hits:
            return ProfileGone()
        if len(hits) > 1:
            raise ListingError("ambiguous_login")
        raw = client.get_raw_user(hits[0].id)
    except OktaNotFound:
        return ProfileGone()
    except OktaUnavailable as exc:
        raise _listing_error(exc) from exc
    return listed_from(raw)


def read_photo(external_id: str, email: str):
    return None
