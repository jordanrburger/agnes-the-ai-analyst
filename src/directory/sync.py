from __future__ import annotations

from dataclasses import dataclass

from src.user_identity import normalize_email

PROVIDERS = ("entra", "okta", "google")
SYNC_PREFIX = "sync:"
SYNC_SOURCES = ("sync:entra", "sync:okta", "sync:google")
LABELS = {"entra": "Microsoft Entra ID", "okta": "Okta", "google": "Google Workspace"}


@dataclass(frozen=True)
class Permission:
    name: str
    where_to_grant: str
    without_it: str


PEOPLE_PERMISSIONS: dict[str, Permission] = {
    "entra": Permission(
        "User.Read.All",
        "App registrations → API permissions → Microsoft Graph → Application → User.Read.All → Grant admin consent",
        'No titles, managers, units or status changes from Entra; no "Only in Entra" list',
    ),
    "okta": Permission(
        "okta.users.read",
        "Applications → the Agnes app → Okta API Scopes → Grant",
        'No titles, managers, units or status changes from Okta; no "Only in Okta" list; '
        "in group mode, only people in the mirrored groups",
    ),
    "google": Permission(
        "https://www.googleapis.com/auth/admin.directory.user.readonly",
        "Admin console → Security → API controls → Domain-wide delegation → the client id → add the scope",
        'No titles, managers, units or status changes from Google; no "Only in Google" list',
    ),
}
GROUP_MEMBERSHIPS_STALE = "Group memberships from {} are not refreshed; people keep the groups they had"
GROUP_PERMISSIONS: dict[str, Permission] = {
    "entra": Permission(
        "GroupMember.Read.All and User.Read.All",
        "App registrations → API permissions → Microsoft Graph → Application → "
        "GroupMember.Read.All and User.Read.All → Grant admin consent",
        GROUP_MEMBERSHIPS_STALE.format("Entra"),
    ),
    "okta": Permission(
        "okta.users.read and the Read-only Administrator role",
        "Applications → the Agnes app → Okta API Scopes → Grant okta.users.read; Admin roles → Read-only Administrator",
        GROUP_MEMBERSHIPS_STALE.format("Okta"),
    ),
    "okta_groups": Permission(
        "okta.groups.read",
        "Applications → the Agnes app → Okta API Scopes → Grant okta.groups.read",
        GROUP_MEMBERSHIPS_STALE.format("Okta"),
    ),
}
GROUP_PERMISSION_CODES: dict[str, frozenset[str]] = {
    "okta": frozenset({"scope_not_granted", "role_missing", "group_listing_forbidden"}),
    "entra": frozenset({"permission_missing"}),
}
SIGNING_NOT_GRANTED = "signing_not_granted"
MISSING_SCOPE = {p: PEOPLE_PERMISSIONS[p].name for p in PROVIDERS}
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


def people_permission(provider: str, *, service_account: str | None = None, client_id: str | None = None) -> Permission:
    permission = PEOPLE_PERMISSIONS[provider]
    if provider != "google":
        return permission
    delegation = "Admin console → Security → API controls → Domain-wide delegation"
    if client_id:
        where = f"{delegation} → the client id {client_id} (service account {service_account}) → add the scope"
    else:
        where = (
            f"{delegation} → the client id of the service account {service_account or 'Agnes runs as'} → add the scope. "
            'The client id is in Google Cloud console → IAM → Service accounts → the account → "OAuth 2 Client ID".'
        )
    return Permission(permission.name, where, permission.without_it)


def signing_permission(service_account: str | None = None) -> Permission:
    account = service_account or "the service account Agnes runs as"
    return Permission(
        "Service Account Token Creator on the service account itself",
        f"Google Cloud console → IAM → Service accounts → {account} → Permissions → Grant access: "
        "add the service account itself with the role Service Account Token Creator",
        "Agnes cannot get a Google token, so no groups or people are read from Google",
    )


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


def people_wanted(provider: str) -> bool:
    if not directory_sync_enabled():
        return False
    settings = source_settings(provider)
    return not (settings.base_url or settings.login_url or settings.base_url_invalid)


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
    return SourceSettings(
        provider=provider,
        kind=SOURCE_KINDS[provider],
        base_url=urls["base_url"],
        login_url=urls["login_url"],
        interval_minutes=_int_in(block.get("interval_minutes"), INTERVAL_MIN, INTERVAL_MAX, INTERVAL_MINUTES[provider]),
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
    missing_permission: str | None = None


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
