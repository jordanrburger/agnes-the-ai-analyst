from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit

RUN_LEASE_S = 1800
VAULT_TOKEN = "ops_export/token"
SECTION = "ops_export"

ALLOWED_HOST_SUFFIXES = (".keboola.com", ".keboola.cloud")
CONNECTION_PREFIX = "connection."
IMPORT_PREFIX = "import."

BUCKET_RE = re.compile(r"^(in|out)\.c-[A-Za-z0-9_-]{1,96}$")
PROJECT_ID_RE = re.compile(r"^[0-9]{0,12}$")
PAT_PREFIX = "kbc_pat_"

INT_SETTINGS: dict[str, tuple[int, int, int]] = {
    "interval_hours": (24, 1, 168),
    "window_days": (7, 1, 90),
}

LOCKED_KEYS = ("endpoint", "bucket", "instance_slug", "project_id")
EDITABLE_KEYS = ("enabled", "include_recent", "include_product_events", *LOCKED_KEYS, *INT_SETTINGS)


class EndpointRefused(ValueError):
    pass


def _text(key: str) -> str:
    from app.instance_config import get_value

    return str(get_value(SECTION, key, default="") or "").strip()


def _bounded(raw: Any, default: int, low: int, high: int) -> int:
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, value))


def enabled() -> bool:
    try:
        from app.switches import switch_value
        from src.repositories import use_pg

        return bool(use_pg() and switch_value("ops_export"))
    except Exception:  # noqa: BLE001
        return False


def include_product_events() -> bool:
    from app.switches import switch_value

    return bool(switch_value("ops_export_product_events"))


def settings() -> dict[str, Any]:
    from app.instance_config import coerce_flag_value, get_value

    out: dict[str, Any] = {
        "enabled": enabled(),
        "endpoint": _text("endpoint"),
        "bucket": _text("bucket"),
        "instance_slug": _text("instance_slug").lower(),
        "project_id": _text("project_id"),
        "include_recent": coerce_flag_value(get_value(SECTION, "include_recent", default=None), True),
        "include_product_events": include_product_events(),
    }
    for key, (default, low, high) in INT_SETTINGS.items():
        out[key] = _bounded(get_value(SECTION, key, default=default), default, low, high)
    return out


def explicit_flag(key: str, section: str = SECTION) -> bool | None:
    from app.instance_config import coerce_flag_value, get_value, reset_cache

    reset_cache()
    raw = get_value(section, key, default=None)
    return None if raw is None else coerce_flag_value(raw, False)


def explicit_enabled(section: str = SECTION) -> bool | None:
    return explicit_flag("enabled", section)


def storage_hosts(endpoint: str) -> tuple[str, str]:
    try:
        parts = urlsplit(endpoint.strip())
        host = (parts.hostname or "").lower()
        port = parts.port
    except ValueError as exc:
        raise EndpointRefused("endpoint is not a valid URL") from exc
    if parts.scheme != "https":
        raise EndpointRefused("endpoint must use https")
    if parts.username or parts.password or parts.query or parts.fragment or parts.path not in ("", "/"):
        raise EndpointRefused("endpoint must be a bare https host")
    if port not in (None, 443):
        raise EndpointRefused("endpoint must use the default https port")
    if not host.endswith(ALLOWED_HOST_SUFFIXES):
        raise EndpointRefused("endpoint host is not a Keboola Storage host")
    if not host.startswith(CONNECTION_PREFIX) or len(host) == len(CONNECTION_PREFIX):
        raise EndpointRefused("endpoint host must be the stack's connection host")
    return host, IMPORT_PREFIX + host[len(CONNECTION_PREFIX) :]


def valid_slug(value: str) -> bool:
    from src.product_events.sink import INSTANCE_SLUG_RE

    return bool(INSTANCE_SLUG_RE.fullmatch(value))


def valid_bucket(value: str) -> bool:
    return bool(BUCKET_RE.fullmatch(value))


def valid_project_id(value: str) -> bool:
    return bool(PROJECT_ID_RE.fullmatch(value))


def is_pat(token: str) -> bool:
    return token.startswith(PAT_PREFIX)
