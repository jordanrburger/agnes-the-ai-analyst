from __future__ import annotations

from typing import Any

from src.repositories import user_group_members_repo, user_groups_repo, users_repo
from src.user_identity import normalize_email


def hidden_group_keys() -> list[str]:
    from app.instance_config import get_value

    raw = get_value("people", "hidden_groups", default=[]) or []
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, list):
        return []
    return [str(k).strip() for k in raw if str(k).strip()]


def hidden_people() -> dict[str, str]:
    keys = hidden_group_keys()
    if not keys:
        return {}
    groups = user_groups_repo()
    group_ids: list[str] = []
    for key in keys:
        found = groups.get(key) or groups.get_by_name(key)
        if found:
            group_ids.append(str(found["id"]))
    if not group_ids:
        return {}
    members = user_group_members_repo().list_active_member_ids_by_group(group_ids)
    user_ids = sorted({uid for ids in members.values() for uid in ids})
    info = users_repo().get_info_by_ids(user_ids) if user_ids else {}
    out: dict[str, str] = {}
    for uid in user_ids:
        email = normalize_email((info.get(uid) or {}).get("email"))
        if email:
            out[email] = uid
    return out


def is_hidden(card: dict[str, Any], hidden: dict[str, str]) -> bool:
    if not hidden:
        return False
    if normalize_email(card.get("email")) in hidden:
        return True
    user_id = card.get("user_id")
    return bool(user_id) and user_id in hidden.values()
