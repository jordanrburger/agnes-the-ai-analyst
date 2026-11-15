from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

import httpx

from src.directory.sync import (
    EMAIL_MAX,
    NAME_MAX,
    TITLE_MAX,
    UNIT_PART_MAX,
    UNIT_PATH_MAX_PARTS,
    base_url_error,
    clean_base_url,
)

HR_KINDS = ("hris:workday", "hris:personio")
SCIM_KIND = "scim"
SOURCE_NAME_MAX = 40
RESERVED_NAMES = frozenset({"admin", "entra", "okta", "google", "sync"})
STATUSES = ("active", "leave", "terminated", "future")
SYNC_FIELDS = ("unit", "manager_email", "title", "name")
DELIVERIES = ("webhook", "daily")
DEFAULT_INTERVAL_MINUTES = 360
DEFAULT_DAILY_CHECK_AT = "03:00"
DEFAULT_REQUEST_BUDGET = 20000
LABELS = {"hris:workday": "Workday", "hris:personio": "Personio", "scim": "SCIM"}


class HrError(Exception):
    def __init__(
        self,
        code: str,
        detail: str | None = None,
        *,
        retry_after: float | None = None,
        missing_scope: str | None = None,
    ) -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail
        self.retry_after = retry_after
        self.missing_scope = missing_scope


@dataclass(frozen=True)
class HrRow:
    key: str
    email: str | None
    name: str | None = None
    title: str | None = None
    unit_path: tuple[str, ...] | None = None
    manager_ids: dict[str, str] = field(default_factory=dict)
    employee_id: str | None = None
    status: str = "active"
    start_date: date | None = None
    end_date: date | None = None
    external_ids: dict[str, str] = field(default_factory=dict)
    present: frozenset[str] = frozenset(SYNC_FIELDS)
    manager_email: str | None = None
    aliases: tuple[str, ...] = ()


@dataclass
class HrListing:
    rows: list[HrRow]
    full: bool
    cursor: str | None
    complete: bool = True
    requests: int = 0


@dataclass(frozen=True)
class HrSettings:
    name: str
    kind: str
    base_url: str | None
    tenant: str | None
    username: str | None
    client_id: str | None
    company_id: str | None
    interval_minutes: int
    rank: int | None
    delivery: str
    daily_check_at: str
    show_future_hires: bool
    request_budget: int
    base_url_invalid: bool = False


def _tenant(value: object) -> str | None:
    text = _text(value, 120)
    return text if text and re.fullmatch(r"[A-Za-z0-9_-]+", text) else None


def secret_name(source: str) -> str:
    return f"directory-{source}-secret"


def webhook_secret_name(source: str) -> str:
    return f"directory-{source}-webhook-secret"


def source_name_error(name: object) -> str | None:
    import re

    if not isinstance(name, str) or not re.fullmatch(r"[a-z][a-z0-9-]{0,39}", name):
        return "name must be 1 to 40 lowercase letters, digits or hyphens, starting with a letter."
    if name in RESERVED_NAMES or name.startswith("sync"):
        return f"the name {name!r} is reserved."
    return None


def _text(value: object, limit: int) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()[:limit].strip()
    return cleaned or None


def _int_in(value: object, low: int, high: int, default: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        return default
    return value


def _clock(value: object) -> str:
    import re

    if isinstance(value, str) and re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", value):
        return value
    return DEFAULT_DAILY_CHECK_AT


def hr_settings(name: str) -> HrSettings | None:
    from app.instance_config import get_value

    block = get_value("directory", "sources", name, default=None)
    if not isinstance(block, dict) or block.get("kind") not in (*HR_KINDS, SCIM_KIND):
        return None
    base = block.get("base_url")
    invalid = False
    url: str | None = None
    if base not in (None, ""):
        if base_url_error(base) is None:
            url = clean_base_url(base)
        else:
            invalid = True
    rank = block.get("rank")
    delivery = block.get("delivery")
    return HrSettings(
        name=name,
        kind=block["kind"],
        base_url=url,
        tenant=_tenant(block.get("tenant")),
        username=_text(block.get("username"), 200),
        client_id=_text(block.get("client_id"), 200),
        company_id=_text(str(block["company_id"]) if block.get("company_id") is not None else None, 60),
        interval_minutes=_int_in(block.get("interval_minutes"), 5, 10080, DEFAULT_INTERVAL_MINUTES),
        rank=rank if isinstance(rank, int) and not isinstance(rank, bool) and rank >= 1 else None,
        delivery=delivery if delivery in DELIVERIES else "webhook",
        daily_check_at=_clock(block.get("daily_check_at")),
        show_future_hires=block.get("show_future_hires") is True,
        request_budget=_int_in(block.get("request_budget"), 10, 1_000_000, DEFAULT_REQUEST_BUDGET),
        base_url_invalid=invalid,
    )


def hr_source_names() -> list[str]:
    from app.instance_config import get_value

    block = get_value("directory", "sources", default=None)
    if not isinstance(block, dict):
        return []
    return sorted(
        name
        for name, settings in block.items()
        if isinstance(settings, dict) and settings.get("kind") in (*HR_KINDS, SCIM_KIND)
    )


def http_client() -> tuple[httpx.Client, bool]:
    from src.net.ssrf_safe_client import build_client

    return build_client(timeout=20, https_only=True, follow_redirects=False), True


def clean_row_text(row: HrRow) -> HrRow:
    parts = [p for p in (_text(part, UNIT_PART_MAX) for part in (row.unit_path or ())) if p][:UNIT_PATH_MAX_PARTS]
    return HrRow(
        key=row.key,
        email=(row.email or "").strip().lower()[:EMAIL_MAX] or None,
        name=_text(row.name, NAME_MAX),
        title=_text(row.title, TITLE_MAX),
        unit_path=tuple(parts) or None,
        manager_ids=row.manager_ids,
        employee_id=_text(row.employee_id, 100),
        status=row.status,
        start_date=row.start_date,
        end_date=row.end_date,
        external_ids=row.external_ids,
        present=row.present,
        manager_email=row.manager_email,
        aliases=row.aliases,
    )


ALLOWED_KEYS = {
    "hris:workday": (
        "kind",
        "base_url",
        "tenant",
        "username",
        "interval_minutes",
        "rank",
        "show_future_hires",
        "request_budget",
    ),
    "hris:personio": (
        "kind",
        "base_url",
        "client_id",
        "company_id",
        "rank",
        "delivery",
        "daily_check_at",
        "show_future_hires",
        "request_budget",
    ),
    "scim": ("kind", "rank", "rate_limit_per_minute"),
}
REQUIRED_KEYS = {
    "hris:workday": ("base_url", "tenant", "username"),
    "hris:personio": ("client_id",),
    "scim": (),
}


def validate_source_settings(name: str, settings: object) -> tuple[str, str] | None:
    import re

    if (error := source_name_error(name)) is not None:
        return "name", error
    if not isinstance(settings, dict):
        return "", "a source's settings must be an object"
    kind = settings.get("kind")
    if kind not in ALLOWED_KEYS:
        return "kind", f"kind must be one of {', '.join(ALLOWED_KEYS)}"
    for key, value in settings.items():
        if key not in ALLOWED_KEYS[kind]:
            return key, f"{key} is not a setting of a {kind} source; use {', '.join(ALLOWED_KEYS[kind])}"
        if value is None:
            continue
        if key == "base_url" and (error := base_url_error(value)):
            return key, error.replace("base_url", key)
        if key in ("interval_minutes", "request_budget", "rate_limit_per_minute") and (
            isinstance(value, bool) or not isinstance(value, int) or value < 1
        ):
            return key, f"{key} must be a whole number from 1"
        if key == "interval_minutes" and not 5 <= value <= 10080:
            return key, "interval_minutes must be a whole number from 5 to 10080"
        if key == "rank" and (isinstance(value, bool) or not isinstance(value, int) or value < 1):
            return key, "rank must be a whole number from 1"
        if key == "delivery" and value not in DELIVERIES:
            return key, f"delivery must be one of {', '.join(DELIVERIES)}"
        if key == "daily_check_at" and not (isinstance(value, str) and re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", value)):
            return key, "daily_check_at must be a UTC time like 03:00"
        if key == "show_future_hires" and not isinstance(value, bool):
            return key, "show_future_hires must be true or false"
        if key in ("tenant", "username", "client_id", "company_id") and (
            not isinstance(value, (str, int))
            or isinstance(value, bool)
            or len(str(value)) > 200
            or not str(value).strip()
        ):
            return key, f"{key} must be a short text"
        if key == "tenant" and not re.fullmatch(r"[A-Za-z0-9_-]{1,120}", str(value)):
            return key, "tenant may contain only letters, digits, hyphens and underscores"
    return None
