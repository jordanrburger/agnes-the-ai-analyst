from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, replace
from typing import Any

SECTION = "group_sources"
KEY = "google"
VAULT_KEY = "group_sources/google_service_account_key"
SWITCH = "google_group_source"
TOKEN_URI = "https://oauth2.googleapis.com/token"
MAX_KEY_BYTES = 32768

MOCK_ENV = "GOOGLE_ADMIN_SDK_MOCK_GROUPS"
SUBJECT_ENV = "GOOGLE_ADMIN_SDK_SUBJECT"
SA_EMAIL_ENV = "GOOGLE_ADMIN_SDK_SA_EMAIL"
PREFIX_ENV = "AGNES_GOOGLE_GROUP_PREFIX"
ADMIN_EMAIL_ENV = "AGNES_GROUP_ADMIN_EMAIL"

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def subject_error(subject: str) -> str | None:
    if not subject:
        return "The Workspace admin address is required."
    if not _EMAIL_RE.match(subject):
        return "Enter the email address of a Workspace admin, for example admin@example.com."
    return None


def sa_email_error(sa_email: str) -> str | None:
    if sa_email and not _EMAIL_RE.match(sa_email):
        return "Enter the service account's email address, for example agnes@project.iam.gserviceaccount.com."
    return None


def admin_group_error(group: str) -> str | None:
    if group and not _EMAIL_RE.match(group):
        return "Enter the Workspace group's email address, for example agnes-admins@example.com."
    return None


def prefix_error(prefix: str) -> str | None:
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in prefix):
        return "The group prefix must not contain control characters."
    return None


@dataclass(frozen=True)
class GoogleConfig:
    managed: bool
    enabled: bool
    subject: str
    sa_email: str
    group_prefix: str
    admin_group: str


def switch_on() -> bool:
    from app.switches import switch_value

    return bool(switch_value(SWITCH))


def environment() -> GoogleConfig:
    def text(name: str) -> str:
        return os.environ.get(name, "").strip()

    return GoogleConfig(
        managed=False,
        enabled=SUBJECT_ENV in os.environ or MOCK_ENV in os.environ,
        subject=text(SUBJECT_ENV),
        sa_email=text(SA_EMAIL_ENV),
        group_prefix=text(PREFIX_ENV).lower(),
        admin_group=text(ADMIN_EMAIL_ENV).lower(),
    )


def saved() -> GoogleConfig:
    from app import instance_config

    def text(key: str) -> str:
        return str(instance_config.get_value(SECTION, KEY, key, default="") or "").strip()

    return GoogleConfig(
        managed=True,
        enabled=instance_config.get_value(SECTION, KEY, "enabled", default=False) is True,
        subject=text("subject"),
        sa_email=text("sa_email"),
        group_prefix=text("group_prefix").lower(),
        admin_group=text("admin_group").lower(),
    )


def has_enabled_key() -> bool:
    from app import instance_config

    return instance_config.get_value(SECTION, KEY, "enabled", default=None) is not None


def managed() -> bool:
    return switch_on() and has_enabled_key()


def load() -> GoogleConfig:
    return saved() if managed() else environment()


def active() -> GoogleConfig:
    from src.request_memo import memoized

    return memoized(("google_config_active",), _active)


def _active() -> GoogleConfig:
    cfg = load()
    if cfg.managed and not cfg.enabled:
        return replace(cfg, group_prefix="", admin_group="")
    return cfg


def admin_group_saved() -> bool:
    from app import instance_config

    return instance_config.get_value(SECTION, KEY, "admin_group", default=None) is not None


def parse_service_account_key(value: str) -> dict[str, Any]:
    try:
        if len(value.encode()) > MAX_KEY_BYTES:
            raise ValueError
        info = json.loads(value)
        if not isinstance(info, dict) or info.get("type") != "service_account":
            raise ValueError
        for field in ("client_email", "private_key", "token_uri"):
            if not isinstance(info.get(field), str) or not info[field].strip():
                raise ValueError
        if info["token_uri"] != TOKEN_URI or not _EMAIL_RE.match(info["client_email"]):
            raise ValueError
        from google.oauth2 import service_account

        service_account.Credentials.from_service_account_info(info)
    except (ValueError, TypeError, KeyError, RecursionError) as exc:
        raise ValueError(
            "The key must be the service account's JSON key file: type service_account, client_email, "
            f"private_key and token_uri {TOKEN_URI}."
        ) from exc
    return info


def service_account_key() -> dict[str, Any] | None:
    from src.repositories import system_secrets_repo

    raw = system_secrets_repo().get(VAULT_KEY)
    if not raw:
        return None
    try:
        return parse_service_account_key(raw)
    except ValueError:
        return None


def key_present() -> bool:
    from src.repositories import system_secrets_repo

    return system_secrets_repo().has(VAULT_KEY)
