from __future__ import annotations

from typing import Optional

READ = "read"
EDIT = "edit"
LEVELS = (READ, EDIT)
EDITABLE_RESOURCE_TYPES = frozenset({"collection"})

_ALIASES = {"read": READ, "reader": READ, "edit": EDIT, "editor": EDIT}


def parse(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    return _ALIASES.get(value.strip().lower())


def validate(resource_type: str, access_level: Optional[str]) -> Optional[str]:
    if access_level is None:
        return None
    if access_level not in LEVELS:
        raise ValueError(f"access_level must be one of {LEVELS}, got {access_level!r}")
    if access_level == EDIT and resource_type not in EDITABLE_RESOURCE_TYPES:
        raise ValueError(f"access_level 'edit' applies only to {sorted(EDITABLE_RESOURCE_TYPES)}")
    return access_level


def of(grant: dict) -> str:
    return EDIT if grant.get("access_level") == EDIT else READ
