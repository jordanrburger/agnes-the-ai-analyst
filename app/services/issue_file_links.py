from __future__ import annotations

import hashlib
import hmac
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

LINK_LIFETIME = timedelta(days=30)
LINK_PATH_PREFIX = "/api/issue-file-links"
SCREENSHOT_LINK_PATH_PREFIX = "/api/issue-screenshot-links"
_SIGNATURE_RE = re.compile(r"\A[0-9a-f]{64}\Z")
_EXPIRES_RE = re.compile(r"\A[0-9]{1,12}\Z")

_KEY_DOMAIN = b"agnes-issues:upload-download-link:v1"
_SCREENSHOT_KEY_DOMAIN = b"agnes-issues:screenshot-view-link:v1"


@dataclass(frozen=True)
class FileLink:
    url: str
    expires_at: datetime


def link_base_url() -> str | None:
    from app.instance_config import get_public_url

    try:
        base = get_public_url().strip().rstrip("/")
        parts = urlsplit(base)
    except Exception:  # noqa: BLE001
        return None
    if parts.scheme != "https" or not parts.hostname or "@" in parts.netloc or parts.query or parts.fragment:
        return None
    return base


def links_available() -> bool:
    return link_base_url() is not None


def _key(domain: bytes) -> bytes:
    from app.auth.jwt import get_signing_secret

    return hmac.new(get_signing_secret().encode(), domain, hashlib.sha256).digest()


def _signature(domain: bytes, *parts: str) -> str:
    message = b"\x00".join(part.encode() for part in parts)
    return hmac.new(_key(domain), message, hashlib.sha256).hexdigest()


def _signature_holds(expected: str, expires: str, signature: str, now: datetime | None) -> bool:
    if not hmac.compare_digest(expected, signature):
        return False
    current = now or datetime.now(UTC)
    return int(expires) > int(current.timestamp())


def _well_formed(expires: str, signature: str) -> bool:
    return bool(_EXPIRES_RE.match(expires) and _SIGNATURE_RE.match(signature))


def _expiry(now: datetime | None) -> datetime:
    return (now or datetime.now(UTC)).replace(microsecond=0) + LINK_LIFETIME


def sign(issue_id: str, upload_id: str, expires: int) -> str:
    return _signature(_KEY_DOMAIN, issue_id, upload_id, str(expires))


def verify(issue_id: str, upload_id: str, expires: str, signature: str, *, now: datetime | None = None) -> bool:
    if not _well_formed(expires, signature):
        return False
    return _signature_holds(sign(issue_id, upload_id, int(expires)), expires, signature, now)


def mint(issue_id: str, upload_id: str, *, now: datetime | None = None) -> FileLink | None:
    base = link_base_url()
    if base is None:
        return None
    expires_at = _expiry(now)
    expires = int(expires_at.timestamp())
    url = f"{base}{LINK_PATH_PREFIX}/{issue_id}/{upload_id}/{expires}/{sign(issue_id, upload_id, expires)}"
    return FileLink(url=url, expires_at=expires_at)


def sign_screenshot(issue_id: str, expires: int) -> str:
    return _signature(_SCREENSHOT_KEY_DOMAIN, issue_id, str(expires))


def verify_screenshot(issue_id: str, expires: str, signature: str, *, now: datetime | None = None) -> bool:
    if not _well_formed(expires, signature):
        return False
    return _signature_holds(sign_screenshot(issue_id, int(expires)), expires, signature, now)


def mint_screenshot(issue_id: str, *, now: datetime | None = None) -> FileLink | None:
    base = link_base_url()
    if base is None:
        return None
    expires_at = _expiry(now)
    expires = int(expires_at.timestamp())
    url = f"{base}{SCREENSHOT_LINK_PATH_PREFIX}/{issue_id}/{expires}/{sign_screenshot(issue_id, expires)}"
    return FileLink(url=url, expires_at=expires_at)


def size_in_mb(size_bytes: int) -> str:
    return f"{size_bytes / 1_000_000:.1f}".removesuffix(".0")


def link_line(filename: str, size_bytes: int, link: FileLink) -> str:
    label = " ".join(str(filename).split()).replace("[", "(").replace("]", ")") or "file"
    until = link.expires_at.astimezone(UTC).date().isoformat()
    return f"[{label} ({size_in_mb(size_bytes)} MB, link valid until {until})]({link.url})"
