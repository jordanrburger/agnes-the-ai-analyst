from __future__ import annotations

from datetime import timedelta
from typing import Any

SECTION = "knowledge_repository"

DEFAULTS: dict[str, Any] = {
    "include_groups": (),
    "max_repository_mb": 500,
    "max_blob_mb": 20,
    "default_local_only_paths": (),
    "lease_ttl_minutes": 20,
    "capture_max_per_run": 5,
}

MAX_LOCAL_ONLY_PATHS = 200
MAX_LEASE_TTL_MINUTES = 24 * 60


def _names(value: Any) -> list[str]:
    items = [value] if isinstance(value, str) else value
    if not isinstance(items, list | tuple):
        return []
    cleaned = (item.strip() for item in items if isinstance(item, str))
    return list(dict.fromkeys(name for name in cleaned if name))


def setting(key: str) -> Any:
    from app.instance_config import get_value

    default = DEFAULTS[key]
    value = get_value(SECTION, key, default=default)
    if isinstance(default, tuple):
        return _names(value) if isinstance(value, list | tuple | str) else list(default)
    if isinstance(value, bool) or not isinstance(value, int):
        return default
    return value if value > 0 else default


def feature_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("knowledge_repository"))


def max_repository_bytes() -> int:
    return int(setting("max_repository_mb")) * 1024 * 1024


def max_blob_bytes() -> int:
    return int(setting("max_blob_mb")) * 1024 * 1024


def lease_ttl() -> timedelta:
    return timedelta(minutes=min(int(setting("lease_ttl_minutes")), MAX_LEASE_TTL_MINUTES))


def capture_max_per_run() -> int:
    return int(setting("capture_max_per_run"))


def in_rollout_audience(user_id: str) -> bool:
    include = {name.lower() for name in setting("include_groups")}
    if not include or not user_id:
        return False
    from src.repositories import user_group_members_repo

    groups = {str(name).lower() for name in user_group_members_repo().list_group_names_for_user(str(user_id))}
    return bool(include & groups)
