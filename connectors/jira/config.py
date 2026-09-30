from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

SECTION = "jira"

SETTING_ENV_NAMES: dict[str, str] = {
    "domain": "JIRA_DOMAIN",
    "email": "JIRA_EMAIL",
    "cloud_id": "JIRA_CLOUD_ID",
    "refresh_fields": "JIRA_REFRESH_FIELDS",
    "org_detail_fields": "JIRA_ORG_DETAIL_FIELDS",
}

SECRET_ENV_NAMES: dict[str, str] = {
    "api_token": "JIRA_API_TOKEN",
    "webhook_secret": "JIRA_WEBHOOK_SECRET",
}

VAULT_KEYS: dict[str, str] = {name: f"{SECTION}/{name}" for name in SECRET_ENV_NAMES}

SECRET_NAMES: tuple[str, ...] = tuple(SECRET_ENV_NAMES)

_warned: set[str] = set()


@dataclass(frozen=True)
class JiraSettings:
    domain: str
    email: str
    api_token: str
    cloud_id: str

    def is_configured(self) -> bool:
        return all([self.domain, self.email, self.api_token])

    def missing(self) -> list[str]:
        required = {"jira.domain": self.domain, "jira.email": self.email, "jira/api_token": self.api_token}
        return [name for name, value in required.items() if not value]


def _warn_once(key: str, message: str, *args: Any) -> None:
    if key in _warned:
        return
    _warned.add(key)
    logger.warning(message, *args)


def _config_value(key: str) -> str:
    try:
        from app.instance_config import get_value

        return str(get_value(SECTION, key, default="") or "").strip()
    except Exception:  # noqa: BLE001 - an unloadable instance.yaml reads as unset, never a crash on a webhook
        _warn_once(f"config_lookup_failed:{key}", "instance.yaml lookup for jira.%s failed; treating it as unset", key)
        return ""


def _vault_value(name: str) -> str:
    try:
        from src.repositories import system_secrets_repo

        return (system_secrets_repo().get(VAULT_KEYS[name]) or "").strip()
    except Exception:  # noqa: BLE001 - an unreadable vault reads as unset and the webhook fails closed
        _warn_once(f"vault_lookup_failed:{name}", "vault lookup for %s failed; treating it as unset", VAULT_KEYS[name])
        return ""


def _env_value(env_name: str) -> str:
    return (os.environ.get(env_name) or "").strip()


def _require_setting(key: str) -> None:
    if key not in SETTING_ENV_NAMES:
        raise ValueError(f"{key!r} is not a Jira setting")


def _require_secret(name: str) -> None:
    if name not in SECRET_ENV_NAMES:
        raise ValueError(f"{name!r} is not a Jira secret")


def resolve_setting(key: str) -> tuple[str, str]:
    _require_setting(key)
    configured = _config_value(key)
    if configured:
        return configured, "config"
    env = _env_value(SETTING_ENV_NAMES[key])
    if env:
        return env, "env"
    return "", "unset"


def setting(key: str) -> str:
    return resolve_setting(key)[0]


def resolve_secret(name: str) -> tuple[str, str]:
    _require_secret(name)
    stored = _vault_value(name)
    if stored:
        return stored, "vault"
    env = _env_value(SECRET_ENV_NAMES[name])
    if env:
        return env, "env"
    return "", "unset"


def secret(name: str) -> str:
    return resolve_secret(name)[0]


def vault_has_row(name: str) -> bool:
    _require_secret(name)
    try:
        from src.repositories import system_secrets_repo

        return bool(system_secrets_repo().has(VAULT_KEYS[name]))
    except Exception:  # noqa: BLE001 - an unreadable vault reports no row
        return False


def secret_status(name: str) -> tuple[str, bool]:
    value, source = resolve_secret(name)
    if source == "unset" and vault_has_row(name):
        return "vault", False
    return source, bool(value)


def webhook_secret() -> str:
    return secret("webhook_secret")


def load_settings() -> JiraSettings:
    return JiraSettings(
        domain=setting("domain"),
        email=setting("email"),
        api_token=secret("api_token"),
        cloud_id=setting("cloud_id"),
    )


def not_configured_message(settings: JiraSettings) -> str:
    return (
        f"Jira is not configured: missing {', '.join(settings.missing())}. Set jira.domain and jira.email "
        "in /admin/server-config and the api_token secret with `agnes admin jira-secret set api_token` "
        "(the legacy JIRA_* environment variables are still read as a fallback)."
    )
