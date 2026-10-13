from __future__ import annotations

from app.instance_config import get_value
from src.repositories import user_group_members_repo


def required_group_names() -> list[str]:
    raw = get_value("session_telemetry", "required_for_groups", default=None)
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, (list, tuple)):
        return []
    return [str(name).strip() for name in raw if str(name).strip()]


def telemetry_required_for(user_id: str) -> bool:
    wanted = {name.casefold() for name in required_group_names()}
    if not wanted or not user_id:
        return False
    names = user_group_members_repo().list_group_names_for_user(user_id)
    return any(str(name).casefold() in wanted for name in names)
