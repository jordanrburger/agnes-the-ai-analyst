from __future__ import annotations

import re
from dataclasses import dataclass

SECTION = "group_sources"
VAULT_KEY = "group_sources/entra_client_secret"

_GUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def tenant_id_error(tenant_id: str) -> str | None:
    if not tenant_id:
        return "The directory (tenant) ID is required."
    if not _GUID_RE.match(tenant_id.strip().lower()):
        return "Enter the directory (tenant) ID as shown on the app registration, for example 11111111-2222-3333-4444-555555555555."
    return None


def client_id_error(client_id: str) -> str | None:
    if not client_id:
        return "The application (client) ID is required."
    if not _GUID_RE.match(client_id.strip().lower()):
        return "Enter the application (client) ID as shown on the app registration."
    return None


def admin_group_error(group_id: str) -> str | None:
    if group_id and not _GUID_RE.match(group_id):
        return (
            "Enter the group's object ID as shown on its Entra page, for example 11111111-2222-3333-4444-555555555555."
        )
    return None


def prefix_error(prefix: str) -> str | None:
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in prefix):
        return "The group prefix must not contain control characters."
    return None


@dataclass(frozen=True)
class EntraConfig:
    enabled: bool
    tenant_id: str
    client_id: str
    group_prefix: str
    admin_group: str = ""

    @property
    def complete(self) -> bool:
        return tenant_id_error(self.tenant_id) is None and client_id_error(self.client_id) is None


def load() -> EntraConfig:
    from app import instance_config

    def text(key: str) -> str:
        return str(instance_config.get_value(SECTION, "entra", key, default="") or "").strip()

    return EntraConfig(
        enabled=instance_config.get_value(SECTION, "entra", "enabled", default=False) is True,
        tenant_id=text("tenant_id").lower(),
        client_id=text("client_id").lower(),
        group_prefix=text("group_prefix"),
        admin_group=text("admin_group").lower(),
    )


def client_secret() -> str | None:
    from src.repositories import system_secrets_repo

    return system_secrets_repo().get(VAULT_KEY)


def client_secret_present() -> bool:
    from src.repositories import system_secrets_repo

    return system_secrets_repo().has(VAULT_KEY)
