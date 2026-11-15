from __future__ import annotations

from dataclasses import dataclass

from src.user_identity import normalize_email

PROVIDERS = ("entra", "okta", "google")
SYNC_PREFIX = "sync:"
SYNC_SOURCES = ("sync:entra", "sync:okta", "sync:google")
LABELS = {"entra": "Microsoft Entra ID", "okta": "Okta", "google": "Google Workspace"}
MISSING_SCOPE = {
    "entra": "User.Read.All",
    "okta": "okta.users.read",
    "google": "https://www.googleapis.com/auth/admin.directory.user.readonly",
}
MISSING_SCOPE_CODES = ("scope_not_granted", "permission_missing")
SETTINGS_PATH = {
    "entra": "Admin > Settings > Access > Microsoft Entra ID group source",
    "okta": "Admin > Settings > Access > Okta group source",
    "google": "Admin > Settings > Access > Google group source",
}
SYNC_FIELDS = ("unit", "manager_email", "title", "name")

UNIT_PART_MAX = 200
UNIT_PATH_MAX_PARTS = 16
TITLE_MAX = 200
NAME_MAX = 200
EMAIL_MAX = 320


def source_for(provider: str) -> str:
    if provider not in PROVIDERS:
        raise ValueError(f"unknown directory sync provider {provider!r}")
    return SYNC_PREFIX + provider


def not_configured_message(provider: str) -> str:
    return (
        f"{LABELS[provider]} is not connected, so there is nothing to read. "
        f"Connect its group source in {SETTINGS_PATH[provider]}, then run directory sync again."
    )


def missing_scope_outcomes() -> list[str]:
    return [f"unavailable:{code}" for code in MISSING_SCOPE_CODES]


DEFAULT_GRACE_DAYS = 30
PHOTO_MISSING_SECONDS = 24 * 3600
INTERVAL_MINUTES = {"entra": 60, "okta": 60, "google": 360}
INTERVAL_MIN = 5
INTERVAL_MAX = 10080
GRACE_DAYS_MAX = 3650
SOURCE_KINDS = {"entra": "idp:entra", "okta": "idp:okta", "google": "idp:google"}
SUSPENDED_IS_LEAVER = frozenset({"sync:google"})
DEPARTED_STATUSES = ("disabled", "deleted")
ACCOUNT_STATUSES = ("active", "suspended", "disabled", "deleted")


def directory_sync_enabled() -> bool:
    from app.instance_config import get_value
    from src.people.switch import people_enabled

    return people_enabled() and get_value("directory", "sync", "enabled", default=False) is True


def departure_grace_days() -> int:
    from app.instance_config import get_value

    value = get_value("directory", "sync", "departure_grace_days", default=DEFAULT_GRACE_DAYS)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return DEFAULT_GRACE_DAYS
    return min(value, GRACE_DAYS_MAX)


def is_departure(source: str, account_status: str | None) -> bool:
    if account_status in DEPARTED_STATUSES:
        return True
    return account_status == "suspended" and source in SUSPENDED_IS_LEAVER


def base_url_error(value: object) -> str | None:
    from urllib.parse import urlsplit

    if not isinstance(value, str) or not value.strip():
        return "base_url must be a web address starting with https://."
    text = value.strip()
    if text != value or any(ord(ch) < 33 or ord(ch) == 127 for ch in text):
        return "base_url must not contain spaces or control characters."
    try:
        parts = urlsplit(text)
        port = parts.port
    except ValueError:
        return "base_url is not a valid web address."
    if parts.scheme != "https":
        return "base_url must start with https://."
    if not parts.hostname or parts.username is not None or parts.password is not None:
        return "base_url must name a host and carry no user name or password."
    if parts.query or parts.fragment:
        return "base_url must not carry a query or a fragment."
    if port not in (None, 443):
        return "base_url must use the standard HTTPS port."
    if len(text) > 300:
        return "base_url is too long."
    return None


def clean_base_url(value: str) -> str:
    return value.strip().rstrip("/")


@dataclass(frozen=True)
class SourceSettings:
    provider: str
    kind: str
    base_url: str | None
    login_url: str | None
    interval_minutes: int
    rank: int | None
    base_url_invalid: bool = False


def _int_in(value: object, low: int, high: int, default: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        return default
    return value


def source_settings(provider: str) -> SourceSettings:
    from app.instance_config import get_value

    if provider not in PROVIDERS:
        raise ValueError(f"unknown directory sync provider {provider!r}")
    block = get_value("directory", "sources", provider, default=None)
    block = block if isinstance(block, dict) else {}
    invalid = False
    urls: dict[str, str | None] = {}
    for key in ("base_url", "login_url"):
        raw = block.get(key)
        if raw is None or raw == "":
            urls[key] = None
        elif base_url_error(raw) is None:
            urls[key] = clean_base_url(raw)
        else:
            urls[key] = None
            invalid = True
    rank = block.get("rank")
    return SourceSettings(
        provider=provider,
        kind=SOURCE_KINDS[provider],
        base_url=urls["base_url"],
        login_url=urls["login_url"],
        interval_minutes=_int_in(block.get("interval_minutes"), INTERVAL_MIN, INTERVAL_MAX, INTERVAL_MINUTES[provider]),
        rank=rank if isinstance(rank, int) and not isinstance(rank, bool) and rank >= 1 else None,
        base_url_invalid=invalid,
    )


@dataclass(frozen=True)
class OrgProfile:
    external_id: str
    unit_path: list[str] | None
    manager_email: str | None
    title: str | None
    name: str | None = None


@dataclass(frozen=True)
class ProfileGone:
    pass


LIST_FIELDS = frozenset({"email", "name", "title", "unit", "manager", "aliases", "employee_id", "status"})


@dataclass(frozen=True)
class ListedUser:
    external_id: str
    email: str | None = None
    present: frozenset[str] = LIST_FIELDS
    name: str | None = None
    title: str | None = None
    unit_path: tuple[str, ...] | None = None
    manager_external_id: str | None = None
    manager_email: str | None = None
    aliases: tuple[str, ...] = ()
    employee_id: str | None = None
    account_status: str = "active"
    removed: str | None = None
    photo_etag: str | None = None


class ListingError(Exception):
    def __init__(self, code: str, missing_scope: str | None = None, detail: str | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.missing_scope = missing_scope
        self.detail = detail


@dataclass
class Listing:
    users: list[ListedUser]
    full: bool
    cursor: str | None
    complete: bool = True


@dataclass(frozen=True)
class ProfileUnavailable:
    code: str
    missing_scope: str | None = None


ReadResult = OrgProfile | ProfileGone | ProfileUnavailable


def _text(value: object, limit: int) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()[:limit].strip()
    return cleaned or None


def clean_profile(
    external_id: str,
    *,
    unit_path: list[str] | None,
    manager: str | None,
    title: str | None,
    name: str | None = None,
) -> OrgProfile:
    parts: list[str] = []
    for part in unit_path or []:
        cleaned = _text(part, UNIT_PART_MAX)
        if cleaned:
            parts.append(cleaned)
    parts = parts[:UNIT_PATH_MAX_PARTS]
    manager_email = normalize_email(manager) if isinstance(manager, str) else ""
    if "@" not in manager_email or len(manager_email) > EMAIL_MAX:
        manager_email = ""
    return OrgProfile(
        external_id=str(external_id or "").strip(),
        unit_path=parts or None,
        manager_email=manager_email or None,
        title=_text(title, TITLE_MAX),
        name=_text(name, NAME_MAX),
    )
