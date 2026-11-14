from __future__ import annotations

import re
import secrets
from collections.abc import Iterable, Mapping
from typing import Any

SWITCH = "issue_connectors"
ID_PREFIX = "icn_"
NAME_MAX_LENGTH = 80
MAX_DOMAINS = 50
MAX_CAP_PER_MIN = 10_000
DEFAULT_FILING_CAP_PER_MIN = 20
DEFAULT_COMMENT_CAP_PER_MIN = 120
SOURCE_SURFACE = "connector"
MAX_REQUEST_BYTES = 1024 * 1024
THREAD_REF_MAX_LENGTH = 512
MESSAGE_ID_MAX_LENGTH = 512
POSTER_ID_MAX_LENGTH = 256
POSTER_NAME_MAX_LENGTH = 200
REPORT_TITLE_MAX_LENGTH = 200
DEFAULT_TITLE_MAX_LENGTH = 120
BODY_MAX_LENGTH = 8000
CAP_WINDOW_SECONDS = 60
BREAKER_WINDOW_SECONDS = 600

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


def default_title(body: str) -> str:
    first = next((line.strip() for line in body.splitlines() if line.strip()), body.strip())
    return first[:DEFAULT_TITLE_MAX_LENGTH]


def match_poster(connector: Mapping[str, Any], email: str | None) -> dict[str, Any] | None:
    address = (email or "").strip().lower()
    local, at, domain = address.rpartition("@")
    if not at or not local or domain not in (connector.get("match_email_domains") or ()):
        return None
    from app.auth.access import is_user_admin
    from src.repositories import users_repo
    from src.service_accounts import is_person

    user = users_repo().get_by_email_ci(address)
    if user is None or user.get("active") is False or not is_person(user) or is_user_admin(user["id"]):
        return None
    return user


def new_link_id() -> str:
    return "icl_" + secrets.token_hex(8)


def violates(exc: Exception, constraint: str) -> bool:
    return constraint in str(getattr(exc, "orig", exc))


class CapReached(Exception):
    pass
