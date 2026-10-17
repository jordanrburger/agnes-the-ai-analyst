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
    groups: tuple[str, ...] = ()
    membership_mode: str = "user"
    admin_group: str = ""

    @property
    def complete(self) -> bool:
        return bool(self.client_id) and domain_error(self.domain) is None

    @property
    def group_centric(self) -> bool:
        return self.membership_mode == "group"


_GROUP_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
MAX_GROUPS = 200
MEMBERSHIP_MODES = ("user", "group")


def parse_groups(raw: object) -> tuple[str, ...]:
    items = re.split(r"[,\s]+", raw) if isinstance(raw, str) else raw if isinstance(raw, list | tuple) else []
    seen: dict[str, None] = {}
    for item in items:
        text = str(item).strip()
        if text:
            seen.setdefault(text)
    return tuple(seen)


def groups_error(groups: tuple[str, ...]) -> str | None:
    if len(groups) > MAX_GROUPS:
        return f"At most {MAX_GROUPS} groups can be read."
    for group in groups:
        if not _GROUP_ID_RE.match(group):
            return f"{group!r} is not an Okta group ID (letters, digits, - and _, for example 00g1abcd2EFGH3ijk4l5)."
    return None


def admin_group_error(group_id: str) -> str | None:
    if group_id and not _GROUP_ID_RE.match(group_id):
        return f"{group_id!r} is not an Okta group ID (letters, digits, - and _, for example 00g1abcd2EFGH3ijk4l5)."
    return None


def prefix_error(prefix: str) -> str | None:
    if any(ch in prefix for ch in ('"', "\\")) or any(ord(ch) < 32 or ord(ch) == 127 for ch in prefix):
        return "The group prefix must not contain quotes, backslashes or control characters."
    return None


def load() -> OktaConfig:
    from app import instance_config

    def text(key: str) -> str:
        return str(instance_config.get_value(SECTION, "okta", key, default="") or "").strip()

    return OktaConfig(
        enabled=instance_config.get_value(SECTION, "okta", "enabled", default=False) is True,
        domain=text("domain").lower(),
        client_id=text("client_id"),
        group_prefix=text("group_prefix"),
        membership_mode="group" if text("membership_mode") == "group" else "user",
        groups=parse_groups(instance_config.get_value(SECTION, "okta", "groups", default=[])),
        admin_group=text("admin_group"),
    )


def signing_key_pem() -> str | None:
    from src.repositories import system_secrets_repo

    return system_secrets_repo().get(VAULT_KEY)
