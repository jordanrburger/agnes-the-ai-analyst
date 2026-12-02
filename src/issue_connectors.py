from __future__ import annotations

import base64
import json
import re
import secrets
from collections.abc import Iterable, Mapping
from typing import Any
from urllib.parse import urlsplit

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
THREAD_URL_MAX_LENGTH = 2048
CAP_WINDOW_SECONDS = 60
BREAKER_WINDOW_SECONDS = 600
SCREENSHOT_WAIT_SECONDS = 20.0

_DOMAIN = re.compile(r"^(?=.{1,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+(?:[a-z]{2,63}|xn--[a-z0-9-]{1,59})$")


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
    from app.auth.admin_gate import cap_subject
    from src.repositories import users_repo
    from src.service_accounts import is_person

    user = users_repo().get_by_email_ci(address)
    if user is None or user.get("active") is False or not is_person(user):
        return None
    cap_subject(user["id"])
    return user


def new_link_id() -> str:
    return "icl_" + secrets.token_hex(8)


def violates(exc: Exception, constraint: str) -> bool:
    return constraint in str(getattr(exc, "orig", exc))


class CapReached(Exception):
    pass


FEED_LIMIT_DEFAULT = 100
FEED_LIMIT_MAX = 200
FEED_SCAN_LIMIT = 1000
FEED_WAIT_MAX_SECONDS = 25
SEQUENCE_BATCH = 500
ACKS_MAX = 100
LINKS_LIMIT_MAX = 100
PENDING_COMMENTS_MAX = 50
RETENTION_DAYS = 7
CURSOR_VERSION = 1


class InvalidCursor(ValueError):
    pass


def encode_cursor(epoch: int, position: int) -> str:
    raw = json.dumps({"v": CURSOR_VERSION, "e": int(epoch), "p": int(position)}, separators=(",", ":"))
    return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def decode_cursor(cursor: str) -> tuple[int, int]:
    try:
        decoded = json.loads(base64.b64decode(cursor + "=" * (-len(cursor) % 4), altchars=b"-_", validate=True))
        epoch, position = decoded["e"], decoded["p"]
    except (ValueError, TypeError, KeyError) as exc:
        raise InvalidCursor(cursor) from exc
    valid = decoded.get("v") == CURSOR_VERSION and all(
        isinstance(n, int) and not isinstance(n, bool) and n >= 0 for n in (epoch, position)
    )
    if not valid:
        raise InvalidCursor(cursor)
    return epoch, position


def withheld_from_connectors(row: Mapping[str, Any]) -> bool:
    from src.issue_privacy import SESSION_ANALYSIS_SIGNALS_SURFACE, issue_right

    return issue_right(row) is not None or row.get("source_surface") == SESSION_ANALYSIS_SIGNALS_SURFACE


def requests_threads(*, source_surface: str, page_url: str | None) -> bool:
    return source_surface != SOURCE_SURFACE and not withheld_from_connectors(
        {"source_surface": source_surface, "page_url": page_url}
    )


def thread_url(value: str | None) -> str | None:
    if value is None:
        return None
    parts = urlsplit(value)
    if (
        parts.scheme != "https"
        or not parts.hostname
        or parts.username is not None
        or parts.password is not None
        or any(ch.isspace() or not ch.isprintable() for ch in value)
    ):
        raise ValueError("thread_url must be an absolute https URL.")
    return value
