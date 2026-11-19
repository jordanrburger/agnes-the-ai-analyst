from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

from src.directory.sync import (
    EMAIL_MAX,
    NAME_MAX,
    TITLE_MAX,
    UNIT_PART_MAX,
    UNIT_PATH_MAX_PARTS,
)

SCIM_KIND = "scim"
RESERVED_NAMES = frozenset({"admin", "entra", "okta", "google", "sync"})
STATUSES = ("active", "terminated")
SYNC_FIELDS = ("unit", "manager_email", "title", "name")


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
    end_date: date | None = None
    external_ids: dict[str, str] = field(default_factory=dict)
    present: frozenset[str] = frozenset(SYNC_FIELDS)
    manager_email: str | None = None
    aliases: tuple[str, ...] = ()


@dataclass(frozen=True)
class HrSettings:
    name: str
    kind: str
    rank: int | None


def source_name_error(name: object) -> str | None:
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


def hr_settings(name: str) -> HrSettings | None:
    from app.instance_config import get_value

    block = get_value("directory", "sources", name, default=None)
    if not isinstance(block, dict) or block.get("kind") != SCIM_KIND:
        return None
    rank = block.get("rank")
    return HrSettings(
        name=name,
        kind=block["kind"],
        rank=rank if isinstance(rank, int) and not isinstance(rank, bool) and rank >= 1 else None,
    )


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
        end_date=row.end_date,
        external_ids=row.external_ids,
        present=row.present,
        manager_email=row.manager_email,
        aliases=row.aliases,
    )


ALLOWED_KEYS = {SCIM_KIND: ("kind", "rank", "rate_limit_per_minute")}


def validate_source_settings(name: str, settings: object) -> tuple[str, str] | None:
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
        if key in ("rank", "rate_limit_per_minute") and (
            isinstance(value, bool) or not isinstance(value, int) or value < 1
        ):
            return key, f"{key} must be a whole number from 1"
    return None
