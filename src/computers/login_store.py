from __future__ import annotations

import json
import logging
import re
import secrets
from datetime import UTC, datetime
from typing import Any

from src.computers import logins
from src.computers.errors import ComputerError

logger = logging.getLogger(__name__)

STORE_PREFIX = logins.STORE_PREFIX
MAX_BYTES = 512 * 1024
MAX_COOKIES_PER_SITE = 300
MAX_LOCAL_PER_SITE = 100
MAX_NAME_CHARS = 256
MAX_COOKIE_VALUE_CHARS = 4096
MAX_LOCAL_VALUE_CHARS = 16384
CAPTURE_REQUEST_TTL_SECONDS = 120
POLL_WAIT_SECONDS = 20.0
TICK_SECONDS = 0.5
PROFILE_RE = re.compile(r"[A-Za-z0-9_-]{0,64}")
SAME_SITE = frozenset({"no_restriction", "lax", "strict", "unspecified"})
CAPTURED_ACTION = "computer.login_store_capture"
INJECTED_ACTION = "computer.login_store_inject"
COOKIE_FIELDS = ("name", "value", "domain", "path", "secure", "httpOnly", "sameSite", "hostOnly", "expirationDate")


def _vault() -> Any:
    from src.repositories import system_secrets_repo

    return system_secrets_repo()


def _coordination() -> Any:
    from app.coordination import coordination

    return coordination()


def _name(computer_id: str) -> str:
    return STORE_PREFIX + computer_id


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _load(computer_id: str) -> dict[str, Any]:
    raw = _vault().get(_name(computer_id))
    empty: dict[str, Any] = {"v": 1, "c": computer_id, "captured_at": "", "sites": {}}
    if not raw:
        return empty
    try:
        data = json.loads(raw)
    except ValueError:
        return empty
    if not isinstance(data, dict) or data.get("c") != computer_id or not isinstance(data.get("sites"), dict):
        logger.error("computer %s: the login store does not belong to it", computer_id)
        return empty
    return data


def _save(computer_id: str, data: dict[str, Any]) -> None:
    _vault().upsert(_name(computer_id), json.dumps(data, separators=(",", ":")))


def _bounded(value: Any, limit: int) -> str | None:
    return value if isinstance(value, str) and len(value) <= limit else None


def clean_cookie(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    name = _bounded(raw.get("name"), MAX_NAME_CHARS)
    value = _bounded(raw.get("value"), MAX_COOKIE_VALUE_CHARS)
    if not name or value is None:
        return None
    cookie: dict[str, Any] = {"name": name, "value": value}
    domain = _bounded(raw.get("domain"), 253)
    if domain:
        cookie["domain"] = domain
    path = _bounded(raw.get("path"), 512)
    cookie["path"] = path if path and path.startswith("/") else "/"
    for flag in ("secure", "httpOnly", "hostOnly"):
        cookie[flag] = bool(raw.get(flag))
    if raw.get("sameSite") in SAME_SITE:
        cookie["sameSite"] = raw["sameSite"]
    expiry = raw.get("expirationDate")
    if isinstance(expiry, (int, float)) and not isinstance(expiry, bool) and expiry > 0:
        cookie["expirationDate"] = float(expiry)
    return cookie


def clean_local(raw: Any) -> dict[str, str]:
    if not isinstance(raw, dict):
        return {}
    items: dict[str, str] = {}
    for key, value in raw.items():
        if len(items) >= MAX_LOCAL_PER_SITE:
            break
        if _bounded(key, MAX_NAME_CHARS) and _bounded(value, MAX_LOCAL_VALUE_CHARS) is not None:
            items[key] = value
    return items


def _size(data: dict[str, Any]) -> int:
    return len(json.dumps(data, separators=(",", ":")))


def _fit(data: dict[str, Any]) -> int:
    dropped = 0
    while _size(data) > MAX_BYTES and data["sites"]:
        largest = max(data["sites"], key=lambda origin: len(json.dumps(data["sites"][origin])))
        del data["sites"][largest]
        dropped += 1
    return dropped


def _capture_key(computer_id: str) -> str:
    return f"computer_login_store/capture/{computer_id}"


def _target_key(computer_id: str) -> str:
    return f"computer_login_store/target/{computer_id}"


def _done_key(computer_id: str, nonce: str) -> str:
    return f"computer_login_store/captured/{computer_id}/{nonce}"


def _valid_profile(profile: str | None) -> str:
    value = profile or ""
    return value if PROFILE_RE.fullmatch(value) else "\0"


def request_capture(computer_id: str, profile: str | None = None) -> str:
    nonce = secrets.token_hex(16)
    coordination = _coordination()
    coordination.kv_set(_target_key(computer_id), profile or "", ttl_s=CAPTURE_REQUEST_TTL_SECONDS)
    coordination.kv_set(_capture_key(computer_id), nonce, ttl_s=CAPTURE_REQUEST_TTL_SECONDS)
    return nonce


def _pending(computer_id: str, profile: str | None = None) -> str | None:
    coordination = _coordination()
    nonce = coordination.kv_get(_capture_key(computer_id))
    if not nonce or coordination.kv_get(_done_key(computer_id, nonce)):
        return None
    if (coordination.kv_get(_target_key(computer_id)) or "") != _valid_profile(profile):
        return None
    return nonce


async def next_command(computer_id: str, token: str, profile: str = "") -> dict[str, Any]:
    import asyncio
    import time

    logins.check_token(computer_id, token)
    deadline = time.monotonic() + POLL_WAIT_SECONDS
    while True:
        nonce = _pending(computer_id, profile)
        if nonce:
            return {"capture": True, "nonce": nonce}
        if time.monotonic() >= deadline:
            return {"capture": False, "nonce": None}
        await asyncio.sleep(TICK_SECONDS)


def _audit(action: str, computer_id: str, params: dict[str, Any]) -> None:
    from src.audit_helpers import log_safe

    log_safe(
        user_id=None,
        action=action,
        resource=f"computer:{computer_id}",
        result="success",
        params={"computer_id": computer_id, **params},
    )


def capture(
    computer_id: str, token: str, sites: list[dict[str, Any]], nonce: str = "", profile: str = ""
) -> dict[str, int]:
    logins.check_token(computer_id, token)
    from src.repositories import computers_repo

    computer = computers_repo().get(computer_id)
    if computer is None:
        raise ComputerError(404, "computer_not_found", "That computer no longer exists.")
    current = _pending(computer_id, profile)
    if not current or not nonce or not secrets.compare_digest(current, nonce):
        raise ComputerError(409, "capture_not_requested", "The owner has not handed the computer back just now.")
    data = _load(computer_id)
    for site in sites:
        origin = logins._comparable(str(site.get("origin") or ""))
        if origin is None or not logins.allowed_by_sites(computer, origin):
            continue
        cookies = [c for c in (clean_cookie(item) for item in (site.get("cookies") or [])[:MAX_COOKIES_PER_SITE]) if c]
        local = clean_local(site.get("local"))
        if not cookies and not local:
            data["sites"].pop(origin, None)
            continue
        data["sites"][origin] = {"cookies": cookies, "local": local, "captured_at": _now()}
    dropped = _fit(data)
    data["captured_at"] = _now()
    _save(computer_id, data)
    _coordination().kv_set(_done_key(computer_id, nonce), "1", ttl_s=CAPTURE_REQUEST_TTL_SECONDS)
    _audit(CAPTURED_ACTION, computer_id, {"sites": len(data["sites"]), "received": len(sites), "dropped": dropped})
    return {"sites": len(data["sites"]), "dropped": dropped}


def list_sites(computer_id: str) -> dict[str, Any]:
    data = _load(computer_id)
    sites = [
        {
            "origin": origin,
            "cookies": len(item.get("cookies") or []),
            "local_items": len(item.get("local") or {}),
            "captured_at": item.get("captured_at"),
        }
        for origin, item in sorted(data["sites"].items())
    ]
    return {"sites": sites, "captured_at": data.get("captured_at") or None}


def clear(computer_id: str) -> bool:
    existed = _vault().get(_name(computer_id)) is not None
    _vault().delete(_name(computer_id))
    return existed


def values(computer_id: str, token: str, since: str) -> dict[str, Any]:
    logins.check_token(computer_id, token)
    from src.repositories import computers_repo

    computer = computers_repo().get(computer_id)
    if computer is None:
        raise ComputerError(404, "computer_not_found", "That computer no longer exists.")
    data = _load(computer_id)
    stamp = data.get("captured_at") or ""
    if since == stamp:
        return {"unchanged": True, "captured_at": stamp, "sites": []}
    sites = [
        {"origin": origin, "cookies": item.get("cookies") or [], "local": item.get("local") or {}}
        for origin, item in sorted(data["sites"].items())
        if logins.allowed_by_sites(computer, origin)
    ]
    _audit(
        INJECTED_ACTION,
        computer_id,
        {
            "sites": len(sites),
            "cookies": sum(len(site["cookies"]) for site in sites),
            "local_items": sum(len(site["local"]) for site in sites),
        },
    )
    return {"unchanged": False, "captured_at": stamp, "sites": sites}
