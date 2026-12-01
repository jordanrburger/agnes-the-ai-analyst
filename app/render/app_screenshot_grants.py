from __future__ import annotations

import hashlib
import itertools
import json
import logging
import re
import secrets
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from services.apps_runner.preview_cookies import APP_SHOT_COOKIE, cookie_spec

logger = logging.getLogger(__name__)

SWITCH = "data_app_screenshots"
TOKEN_PREFIX = "as."
COOKIE_NAME = APP_SHOT_COOKIE
IDENTITY_FIELDS = ("data_identity", "owner_user_id", "service_account")
REFUSED = "screenshot_refused"
DISABLED = "screenshot_disabled"
_TOKEN_BYTES = 32
_TOKEN_SHAPE = re.compile(r"as\.[A-Za-z0-9_-]{43}")

_ws_lock = threading.Lock()
_ws_listeners: dict[str, dict[int, Callable[[], None]]] = {}
_ws_seq = itertools.count()


class AppShotRefused(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class AppShotGrant:
    token: str
    cookie: dict[str, Any]
    host: str
    url: str
    authority: dict[str, Any]
    expires_at: float


@dataclass(frozen=True)
class AppShotPass:
    row: dict[str, Any]
    deployment_id: str
    lease_token: str
    expires_at: float
    authority: dict[str, Any] = field(default_factory=dict)


def grant_key(token: str) -> str:
    return "app-shot-grant:" + hashlib.sha256(token.encode("utf-8")).hexdigest()


def is_app_shot_token(token: str | None) -> bool:
    return bool(token) and _TOKEN_SHAPE.fullmatch(str(token)) is not None


def screenshots_enabled() -> bool:
    from app import switches
    from app.instance_config import feature_enabled
    from app.render.settings import preview_settings

    return (
        bool(switches.switch_value(SWITCH))
        and preview_settings().enabled
        and feature_enabled("data_apps", "enabled", env_var="AGNES_DATA_APPS_ENABLED", default=False)
    )


def subdomain_base() -> str:
    from app.instance_config import get_data_apps_config

    return str(get_data_apps_config().get("subdomain_base") or "").strip().strip(".").lower()


def app_host(slug: str) -> str | None:
    base = subdomain_base()
    return f"{slug}.{base}".lower() if base and slug else None


def authority_of(row: Mapping[str, Any], deployment_id: str) -> dict[str, Any]:
    from src.data_apps.identity import data_identity_value, service_account_of

    return {
        "data_identity": data_identity_value(row),
        "owner_user_id": str(row.get("owner_user_id") or ""),
        "service_account": service_account_of(row),
        "deployment_id": str(deployment_id),
        "deployed_sha": str(row.get("deployed_sha") or ""),
    }


def identity_matches(bound: Mapping[str, Any] | None, row: Mapping[str, Any]) -> bool:
    if not isinstance(bound, Mapping):
        return False
    current = authority_of(row, "")
    return all(bound.get(name) == current[name] for name in IDENTITY_FIELDS)


def ineligible_reason(row: Mapping[str, Any] | None, *, author_cover: bool | None = None) -> str | None:
    from src.data_apps.identity import viewer_mode

    if row is None:
        return "skipped_missing"
    if row.get("repo_mode") == "linked":
        return "skipped_linked"
    if row.get("trashed_at") or row.get("state") == "linked_hidden":
        return "skipped_trashed"
    if row.get("is_draft"):
        return "skipped_draft"
    if not row.get("deployed_sha"):
        return "skipped_not_deployed"
    if viewer_mode(row):
        return "skipped_viewer_identity"
    if not subdomain_base():
        return "skipped_path_mode"
    if author_cover is None:
        from src.repositories import data_app_files_repo

        author_cover = bool(data_app_files_repo().cover_paths([str(row["id"])]))
    if author_cover:
        return "skipped_author_cover"
    return None


def mint_app_screenshot(*, row: Mapping[str, Any], deployment_id: str, lease_token: str, ttl_s: int) -> AppShotGrant:
    from app.coordination.factory import coordination

    if not screenshots_enabled():
        raise AppShotRefused(DISABLED)
    reason = ineligible_reason(row)
    if reason is not None:
        raise AppShotRefused(reason)
    host = app_host(str(row["slug"]))
    if not host or not deployment_id or not lease_token:
        raise AppShotRefused(REFUSED)
    token = TOKEN_PREFIX + secrets.token_urlsafe(_TOKEN_BYTES)
    expires_at = time.time() + int(ttl_s)
    authority = authority_of(row, deployment_id)
    ticket = {
        "app_id": str(row["id"]),
        "slug": str(row["slug"]),
        "deployment_id": str(deployment_id),
        "lease": str(lease_token),
        "host": host,
        "authority": authority,
        "expires_at": expires_at,
    }
    coordination().kv_set(grant_key(token), json.dumps(ticket), ttl_s=int(ttl_s))
    return AppShotGrant(
        token=token,
        cookie=cookie_spec(token, host),
        host=host,
        url=f"https://{host}/",
        authority=authority,
        expires_at=expires_at,
    )


def _ticket(token: str) -> dict[str, Any] | None:
    from app.coordination.factory import coordination

    raw = coordination().kv_get(grant_key(token))
    if not raw:
        return None
    ticket = json.loads(raw)
    return ticket if isinstance(ticket, dict) else None


def check_app_screenshot(token: str | None, *, host: str, slug: str) -> AppShotPass | str:
    from app.coordination.base import CoordinationUnavailable
    from src.repositories import RequiresPostgresBackend, data_app_screenshots_repo, data_apps_repo

    if not is_app_shot_token(token):
        return REFUSED
    try:
        if not screenshots_enabled():
            return DISABLED
        ticket = _ticket(str(token))
        if ticket is None:
            return REFUSED
        expires_at = float(ticket["expires_at"])
        deployment_id = str(ticket["deployment_id"])
        lease = str(ticket["lease"])
        bound = ticket["authority"]
        if (
            str(ticket["host"]) != (host or "").rstrip(".").lower()
            or str(ticket["slug"]) != slug
            or time.time() >= expires_at
            or not deployment_id
            or not lease
        ):
            return REFUSED
        row = data_apps_repo().get_by_slug(slug)
        if row is None or str(row["id"]) != str(ticket["app_id"]):
            return REFUSED
        if ineligible_reason(row) is not None:
            return REFUSED
        if not identity_matches(bound, row) or bound.get("deployed_sha") != str(row.get("deployed_sha") or ""):
            return REFUSED
        shots = data_app_screenshots_repo()
        if shots.current_deployment(str(row["id"])) != deployment_id:
            return REFUSED
        if not shots.lease_holds(str(row["id"]), deployment_id, lease):
            return REFUSED
    except (RequiresPostgresBackend, CoordinationUnavailable, KeyError, TypeError, ValueError, AttributeError):
        return REFUSED
    return AppShotPass(row=row, deployment_id=deployment_id, lease_token=lease, expires_at=expires_at, authority=bound)


def revoke_app_screenshot(token: str) -> None:
    from app.coordination.base import CoordinationUnavailable
    from app.coordination.factory import coordination

    if not token:
        return
    key = grant_key(token)
    try:
        coordination().kv_delete(key)
    except CoordinationUnavailable:
        logger.warning("app screenshot grant could not be deleted; it expires with its ttl")
    _notify(key)


def watch_ws(token: str, on_revoke: Callable[[], None]) -> Callable[[], None]:
    key = grant_key(token)
    number = next(_ws_seq)
    with _ws_lock:
        _ws_listeners.setdefault(key, {})[number] = on_revoke

    def unwatch() -> None:
        with _ws_lock:
            group = _ws_listeners.get(key)
            if group is not None:
                group.pop(number, None)
                if not group:
                    _ws_listeners.pop(key, None)

    return unwatch


def _notify(key: str) -> None:
    with _ws_lock:
        group = _ws_listeners.pop(key, {})
    for on_revoke in group.values():
        try:
            on_revoke()
        except Exception:  # noqa: BLE001
            logger.debug("closing an app screenshot websocket failed", exc_info=True)
