from __future__ import annotations

import hashlib
import logging
import os
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

DEFAULT_SUBSCRIPTION_DAYS = 25
DEFAULT_RENEW_WITHIN_HOURS = 72
_GRAPH_MAX_SUBSCRIPTION_DAYS = 30
_NON_PUBLIC_HOSTS = frozenset({"localhost", "127.0.0.1", "0.0.0.0", "::1", "[::1]"})


class SubscriptionError(RuntimeError):
    def __init__(self, error: str, message: str, *, status_code: int = 409) -> None:
        super().__init__(message)
        self.error = error
        self.message = message
        self.status_code = status_code

    def as_detail(self) -> dict[str, str]:
        return {"error": self.error, "message": self.message}


def _int_env(name: str, default: int, *, minimum: int, maximum: int) -> int:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        logger.warning("sharepoint subscriptions: ignoring non-integer %s=%r", name, raw)
        return default
    return max(minimum, min(maximum, value))


def subscription_days() -> int:
    return _int_env(
        "AGNES_SP_SUBSCRIPTION_DAYS", DEFAULT_SUBSCRIPTION_DAYS, minimum=1, maximum=_GRAPH_MAX_SUBSCRIPTION_DAYS
    )


def renew_within_hours() -> int:
    return _int_env("AGNES_SP_SUBSCRIPTION_RENEW_WITHIN_HOURS", DEFAULT_RENEW_WITHIN_HOURS, minimum=1, maximum=24 * 29)


def resolve_notification_base_url(request: Any = None) -> str:
    from app.auth.public_url import public_base_url

    base = public_base_url(request=request).rstrip("/")
    parsed = urlsplit(base)
    host = (parsed.hostname or "").lower()
    fix = (
        "Set AGNES_BASE_URL (or SERVER_URL) to this instance's public HTTPS origin — "
        "Microsoft Graph calls the notification URL back during subscription creation, "
        "so it must be publicly reachable from the internet."
    )
    if parsed.scheme != "https":
        raise SubscriptionError("public_url_not_configured", f"public URL {base!r} is not https. {fix}")
    if not host or host in _NON_PUBLIC_HOSTS or host.endswith(".localhost") or "." not in host:
        raise SubscriptionError("public_url_not_configured", f"public URL {base!r} is not publicly resolvable. {fix}")
    return base


def receiver_url(connection_id: str, *, base_url: str) -> str:
    return f"{base_url}/api/webhooks/sharepoint/{connection_id}"


def client_state_fingerprint(secret: str) -> str:
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()[:32]


def require_receiver_enabled() -> None:
    from app.instance_config import feature_enabled

    if not feature_enabled("sharepoint", "enabled", env_var="AGNES_SHAREPOINT_ENABLED", default=False):
        raise SubscriptionError(
            "sharepoint_disabled",
            "sharepoint.enabled is false — the receiver route answers 404, so any subscription "
            "created now would be torn down by Graph after its delivery failures. Enable it in "
            "instance.yaml (or AGNES_SHAREPOINT_ENABLED) first.",
        )


def parse_iso(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def graph_expiry(now: datetime) -> str:
    return (now + timedelta(days=subscription_days())).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def needs_renewal(expires_at: Any, now: datetime) -> bool:
    parsed = parse_iso(expires_at)
    if parsed is None:
        return True
    return parsed <= now + timedelta(hours=renew_within_hours())


def is_expired(expires_at: Any, now: datetime) -> bool:
    parsed = parse_iso(expires_at)
    return parsed is not None and parsed <= now


def returned_expiry(body: dict[str, Any], requested: str) -> str:
    value = body.get("expirationDateTime")
    return value if isinstance(value, str) and value.strip() else requested
