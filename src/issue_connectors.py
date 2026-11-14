from __future__ import annotations

import re
import secrets
from collections.abc import Iterable

SWITCH = "issue_connectors"
ID_PREFIX = "icn_"
NAME_MAX_LENGTH = 80
MAX_DOMAINS = 50
MAX_CAP_PER_MIN = 10_000
DEFAULT_FILING_CAP_PER_MIN = 20
DEFAULT_COMMENT_CAP_PER_MIN = 120

_DOMAIN = re.compile(r"^(?=.{1,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+(?:[a-z]{2,63}|xn--[a-z0-9-]{1,59})$")


def connectors_on() -> bool:
    from app.switches import switch_value

    return bool(switch_value(SWITCH))


def new_connector_id() -> str:
    return ID_PREFIX + secrets.token_hex(8)


def service_account_slug(connector_id: str) -> str:
    return connector_id.replace("_", "-")


class InvalidDomain(ValueError):
    def __init__(self, domain: str) -> None:
        super().__init__(domain)
        self.domain = domain


def normalize_domains(domains: Iterable[str]) -> list[str]:
    folded: list[str] = []
    for raw in domains:
        domain = str(raw).strip().lower().lstrip("@").rstrip(".")
        if not _DOMAIN.match(domain):
            raise InvalidDomain(str(raw))
        if domain not in folded:
            folded.append(domain)
    return folded
