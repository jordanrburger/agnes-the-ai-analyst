from __future__ import annotations

import re
from dataclasses import dataclass

SECTION = "group_sources"
VAULT_KEY = "group_sources/okta_signing_key"

_LABEL = r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?"
_DOMAIN_RE = re.compile(rf"^(?=.{{4,253}}$){_LABEL}(\.{_LABEL})+$")


def domain_error(domain: str) -> str | None:
    if not domain:
        return "The Okta domain is required, for example acme.okta.com."
    if domain != domain.strip().lower():
        return "The Okta domain must be lower-case with no spaces."
    if any(ch in domain for ch in ("/", ":", "@")):
        return "Enter the host name only, for example acme.okta.com."
    if not _DOMAIN_RE.match(domain):
        return "That is not a valid host name."
    if all(part.isdigit() for part in domain.split(".")):
        return "An IP address is not allowed."
    return None


@dataclass(frozen=True)
class OktaConfig:
    enabled: bool
    domain: str
    client_id: str
    group_prefix: str

    @property
    def complete(self) -> bool:
        return bool(self.client_id) and domain_error(self.domain) is None


def load() -> OktaConfig:
    from app import instance_config

    def text(key: str) -> str:
        return str(instance_config.get_value(SECTION, "okta", key, default="") or "").strip()

    return OktaConfig(
        enabled=instance_config.get_value(SECTION, "okta", "enabled", default=False) is True,
        domain=text("domain").lower(),
        client_id=text("client_id"),
        group_prefix=text("group_prefix"),
    )


def signing_key_pem() -> str | None:
    from src.repositories import system_secrets_repo

    return system_secrets_repo().get(VAULT_KEY)
