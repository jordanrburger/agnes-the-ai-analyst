from __future__ import annotations

from dataclasses import dataclass

from src.user_identity import normalize_email

PROVIDERS = ("entra", "okta", "google")
SYNC_PREFIX = "sync:"
SYNC_SOURCES = ("sync:entra", "sync:okta", "sync:google")
CLOCK_PREFIX = "directory_sync:"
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


def clock_source(provider: str) -> str:
    if provider not in PROVIDERS:
        raise ValueError(f"unknown directory sync provider {provider!r}")
    return CLOCK_PREFIX + provider


SYNC_RELEASED = False
SYNC_LATER_MESSAGE = "Reading from an identity provider arrives with the scheduled sync."


def directory_sync_enabled() -> bool:
    if not SYNC_RELEASED:
        return False
    from app.instance_config import get_value
    from src.people.switch import people_enabled

    return people_enabled() and get_value("directory", "sync", "enabled", default=False) is True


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
