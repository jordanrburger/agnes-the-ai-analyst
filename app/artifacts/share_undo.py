from __future__ import annotations

from typing import Any


def _group_level(state: dict, group_id: str) -> str | None:
    level = (state.get("levels") or {}).get(group_id)
    if level:
        return str(level)
    return "read" if group_id in (state.get("group_ids") or []) else None


def _group_end(state: dict, group_id: str) -> str | None:
    end = (state.get("group_ends") or {}).get(group_id) or {}
    value = end.get("ends_at")
    return str(value) if value else None


def _user_end(row: dict | None) -> str | None:
    value = (row or {}).get("ends_at")
    return str(value) if value else None


def _users_by_email(state: dict) -> dict[str, dict]:
    return {str(u["email"]).casefold(): u for u in (state.get("users") or []) if u.get("email")}


def share_undo(
    artifact_id: str,
    before: dict,
    after: dict,
    group_ids: list[str],
    emails: list[str],
    shareable_groups: dict[str, str],
    *,
    everyone: bool = False,
) -> dict[str, Any]:
    old_users, new_users = _users_by_email(before), _users_by_email(after)
    users = []
    for email in dict.fromkeys(e.casefold() for e in emails):
        old, new = old_users.get(email), new_users.get(email)
        row = new or old or {}
        users.append(
            {
                "email": str(row.get("email") or email),
                "name": row.get("name") or None,
                "before": old.get("level") if old else None,
                "after": new.get("level") if new else None,
                "ends_before": _user_end(old),
                "ends_after": _user_end(new),
            }
        )
    groups = [
        {
            "id": gid,
            "name": shareable_groups.get(gid, gid),
            "before": _group_level(before, gid),
            "after": _group_level(after, gid),
            "ends_before": _group_end(before, gid),
            "ends_after": _group_end(after, gid),
        }
        for gid in dict.fromkeys(group_ids)
    ]
    if everyone:
        groups.append(
            {
                "id": "everyone",
                "name": shareable_groups.get("everyone", "Everyone"),
                "before": _group_level(before, "everyone"),
                "after": _group_level(after, "everyone"),
                "ends_before": _group_end(before, "everyone"),
                "ends_after": _group_end(after, "everyone"),
            }
        )
    restorable = all(g["before"] is None or g["id"] in shareable_groups for g in groups)
    return {"artifact_id": artifact_id, "groups": groups, "users": users, "restorable": restorable}


__all__ = ["share_undo"]
