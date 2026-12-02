from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.instance_config import get_value
from app.switches import switch_value

ENVIRONMENTS: tuple[str, ...] = ("sandbox", "production")
APNS_HOSTS: dict[str, str] = {
    "sandbox": "api.sandbox.push.apple.com",
    "production": "api.push.apple.com",
}
SIGNING_KEY_VAULT_KEYS: dict[str, str] = {env: f"push/apns/{env}/signing_key" for env in ENVIRONMENTS}
DEFAULT_TOPIC = "com.keboola.agnes.ios"
DEFAULT_MAX_DEVICES_PER_USER = 10
DEFAULT_REGISTRATIONS_PER_HOUR = 30
DEFAULT_INBOX_MAX_AGE_MINUTES = 30
DEFAULT_INBOX_BURST_LIMIT = 5


@dataclass(frozen=True)
class ApnsConfig:
    enabled: bool
    team_id: str
    topic: str
    key_ids: dict[str, str]


def _text(*keys: str, default: str = "") -> str:
    raw: Any = get_value(*keys, default=default)
    return str(raw).strip() if raw is not None else default


def _positive_int(*keys: str, default: int) -> int:
    raw: Any = get_value(*keys, default=default)
    if isinstance(raw, bool):
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


def apns_enabled() -> bool:
    return bool(switch_value("push_notifications"))


def apns_config() -> ApnsConfig:
    return ApnsConfig(
        enabled=apns_enabled(),
        team_id=_text("push", "apns", "team_id"),
        topic=_text("push", "apns", "topic", default=DEFAULT_TOPIC) or DEFAULT_TOPIC,
        key_ids={env: _text("push", "apns", f"{env}_key_id") for env in ENVIRONMENTS},
    )


def max_devices_per_user() -> int:
    return _positive_int("push", "max_devices_per_user", default=DEFAULT_MAX_DEVICES_PER_USER)


def registrations_per_hour() -> int:
    return _positive_int("push", "registrations_per_hour", default=DEFAULT_REGISTRATIONS_PER_HOUR)


def inbox_max_age_minutes() -> int:
    return _positive_int("push", "inbox_max_age_minutes", default=DEFAULT_INBOX_MAX_AGE_MINUTES)


def inbox_burst_limit() -> int:
    return _positive_int("push", "inbox_burst_limit", default=DEFAULT_INBOX_BURST_LIMIT)


def signing_key(environment: str) -> str | None:
    vault_key = SIGNING_KEY_VAULT_KEYS.get(environment)
    if vault_key is None:
        return None
    from src.repositories import system_secrets_repo

    value = system_secrets_repo().get(vault_key)
    return value if value else None


def credentials_ready(config: ApnsConfig, environment: str) -> bool:
    return bool(config.enabled and config.team_id and config.key_ids.get(environment) and signing_key(environment))
