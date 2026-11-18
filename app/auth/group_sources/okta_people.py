from __future__ import annotations

import json
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Any

from app.auth.directory_sync import retry
from app.auth.group_sources import okta, okta_config
from app.auth.group_sources.okta_client import OktaClient, OktaNotFound, OktaUnavailable
from app.auth.group_sources.okta_config import OktaConfig
from src.directory.sync import MISSING_SCOPE, PEOPLE_PERMISSIONS, ListedUser, Listing, ListingError, ProfileGone

OVERLAP = timedelta(minutes=5)
FULL_EVERY = timedelta(hours=24)
EPOCH = "1970-01-01T00:00:00.000Z"
MAX_PAGES = 5000
STATUS_MAP = {"SUSPENDED": "suspended", "DEPROVISIONED": "disabled"}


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


def _config() -> tuple[OktaConfig, str]:
    cfg = okta_config.load()
    signing_key = okta_config.signing_key_pem() if cfg.enabled and cfg.complete else None
    if not signing_key:
        raise ListingError("not_configured")
    return cfg, signing_key


def _client() -> OktaClient:
    return okta.directory_client(*_config())


def _refused_listing(cfg: OktaConfig, signing_key: str, refusal: OktaUnavailable) -> Listing:
    if not cfg.group_centric or refusal.code != "scope_not_granted":
        raise _listing_error(refusal) from refusal
    try:
        users = okta.mirrored_people(cfg, signing_key)
    except OktaUnavailable as exc:
        raise _listing_error(refusal) from exc
    return Listing(
        users=users,
        full=False,
        cursor=None,
        complete=False,
        missing_permission=PEOPLE_PERMISSIONS["okta"].name,
    )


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
    cfg, signing_key = _config()
    client = okta.directory_client(cfg, signing_key)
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
            return _refused_listing(cfg, signing_key, exc.cause)
        raise
    except OktaUnavailable as exc:
        return _refused_listing(cfg, signing_key, exc)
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
