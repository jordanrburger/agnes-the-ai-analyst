from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

SECTION = "jira"

SETTING_ENV_NAMES: dict[str, str] = {
    "domain": "JIRA_DOMAIN",
    "email": "JIRA_EMAIL",
    "cloud_id": "JIRA_CLOUD_ID",
    "refresh_fields": "JIRA_REFRESH_FIELDS",
    "org_detail_fields": "JIRA_ORG_DETAIL_FIELDS",
    "project": "JIRA_PROJECT",
}

SECRET_ENV_NAMES: dict[str, str] = {
    "api_token": "JIRA_API_TOKEN",
    "webhook_secret": "JIRA_WEBHOOK_SECRET",
}

VAULT_KEYS: dict[str, str] = {name: f"{SECTION}/{name}" for name in SECRET_ENV_NAMES}

SECRET_NAMES: tuple[str, ...] = tuple(SECRET_ENV_NAMES)

PROJECT_KEY_PATTERN = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")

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
    except Exception:  # noqa: BLE001
        _warn_once(f"config_lookup_failed:{key}", "instance.yaml lookup for jira.%s failed; treating it as unset", key)
        return ""


def _vault_lookup(name: str) -> tuple[str, bool]:
    try:
        from src.repositories import system_secrets_repo

        repo = system_secrets_repo()
        value = (repo.get(VAULT_KEYS[name]) or "").strip()
        if value:
            return value, True
        return "", bool(repo.has(VAULT_KEYS[name]))
    except Exception:  # noqa: BLE001
        _warn_once(f"vault_lookup_failed:{name}", "vault lookup for %s failed; treating it as unset", VAULT_KEYS[name])
        return "", True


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
    env = (os.environ.get(SETTING_ENV_NAMES[key]) or "").strip()
    if env:
        return env, "env"
    return "", "unset"


def setting(key: str) -> str:
    return resolve_setting(key)[0]


def resolve_secret(name: str) -> tuple[str, str]:
    _require_secret(name)
    stored, vault_owns_it = _vault_lookup(name)
    if vault_owns_it:
        return stored, "vault"
    env = os.environ.get(SECRET_ENV_NAMES[name]) or ""
    if env:
        return env, "env"
    return "", "unset"


def secret(name: str) -> str:
    return resolve_secret(name)[0]


def secret_status(name: str) -> tuple[str, bool]:
    value, source = resolve_secret(name)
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


def parquet_dir() -> Path:
    override = (os.environ.get("JIRA_PARQUET_DIR") or "").strip()
    if override:
        return Path(override).resolve()
    from app.utils import get_data_dir

    return (get_data_dir() / "extracts" / "jira" / "data").resolve()


def project_key() -> str:
    value, source = resolve_setting("project")
    if value and not PROJECT_KEY_PATTERN.match(value):
        raise ValueError(f"jira.project from {source} is not a Jira project key (letters, digits, underscore)")
    return value
