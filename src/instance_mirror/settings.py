from __future__ import annotations

from datetime import UTC, date, datetime, time
from typing import Any
from urllib.parse import urlsplit

from src.instance_mirror.entities import ROOTS

SECTION = "instance_mirror"
VAULT_TOKEN = "instance_mirror/token"
JOB_KIND = "instance-mirror-sync"
ENQUEUE_KEY = "instance-mirror-sync"
ENQUEUE_KEY_MANUAL = "instance-mirror-sync-manual"
ENQUEUE_KEY_RESET = "instance-mirror-sync-reset"
LOCK_KEY = "instance-mirror-run"
RUN_LEASE_S = 3600
DEFAULT_INTERVAL = 60
INTERVAL_RANGE = (15, 1440)
RECONCILE_EVERY_HOURS = 24
ENTITY_NAMES = tuple(root.name for root in ROOTS)


class SourceRefused(ValueError):
    pass


def check_source_url(value: str) -> str:
    text = (value or "").strip().rstrip("/")
    if not text:
        return ""
    try:
        parts = urlsplit(text)
        port = parts.port
    except ValueError as exc:
        raise SourceRefused("source_url is not a valid URL") from exc
    if parts.scheme not in ("https", "http") or not parts.hostname:
        raise SourceRefused("source_url must be an http(s) address")
    if parts.username or parts.password or parts.query or parts.fragment or parts.path not in ("", "/"):
        raise SourceRefused("source_url must be a bare address with no path, credentials or query")
    if parts.scheme == "http" and parts.hostname not in ("localhost", "127.0.0.1", "::1"):
        raise SourceRefused("source_url must use https outside this machine")
    host = parts.hostname if ":" not in parts.hostname else f"[{parts.hostname}]"
    return f"{parts.scheme}://{host}" + (f":{port}" if port else "")


def parse_since(raw: Any) -> str | None:
    if raw is None:
        return None
    if isinstance(raw, datetime):
        value = raw
    elif isinstance(raw, date):
        value = datetime.combine(raw, time.min)
    else:
        text = str(raw).strip()
        if not text:
            return None
        try:
            value = datetime.fromisoformat(text)
        except ValueError:
            raise ValueError("since must be an ISO date or datetime, for example 2026-11-27") from None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat()


def _interval(raw: Any) -> int:
    low, high = INTERVAL_RANGE
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_INTERVAL
    return max(low, min(high, value))


def _entities(raw: Any) -> tuple[str, ...]:
    if not isinstance(raw, (list, tuple)) or not raw:
        return ENTITY_NAMES
    wanted = {str(value) for value in raw}
    return tuple(name for name in ENTITY_NAMES if name in wanted)


def settings() -> dict[str, Any]:
    from app.instance_config import get_value

    raw_url = str(get_value(SECTION, "source_url", default="") or "")
    try:
        source_url = check_source_url(raw_url)
        url_error = None
    except SourceRefused as exc:
        source_url, url_error = "", str(exc)
    try:
        since = parse_since(get_value(SECTION, "since", default=None))
        since_error = None
    except ValueError as exc:
        since, since_error = None, str(exc)
    return {
        "source_url": source_url,
        "source_url_error": url_error,
        "interval_minutes": _interval(get_value(SECTION, "interval_minutes", default=DEFAULT_INTERVAL)),
        "entities": list(_entities(get_value(SECTION, "entities", default=None))),
        "since": since,
        "since_error": since_error,
    }


def token() -> str | None:
    from src.repositories import system_secrets_repo

    value = system_secrets_repo().get(VAULT_TOKEN)
    return (str(value).strip() or None) if value else None


def has_token() -> bool:
    from src.repositories import system_secrets_repo

    return bool(system_secrets_repo().has(VAULT_TOKEN))


def configured() -> bool:
    try:
        from src.repositories import use_pg

        return bool(use_pg() and settings()["source_url"] and has_token())
    except Exception:  # noqa: BLE001
        return False
