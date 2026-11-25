from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from src.audit_helpers import log_safe
from src.repositories import owned_groups_repo, use_pg
from src.repositories.owned_groups_pg import MEMBER_SOURCE, GroupNameTaken

TERM = "owned group"
SWITCH = "owned_groups"
MAX_MEMBERS_PER_CALL = 20000


class OwnedGroupNotFound(Exception):
    pass


@dataclass
class MembersOutcome:
    group_id: str
    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)


def create(name: str, description: str | None, owner_id: str, actor: dict, audit: dict | None = None) -> dict:
    with owned_groups_repo().transaction() as conn:
        group = owned_groups_repo().create(conn, name, description, owner_id, actor.get("email") or owner_id)
    _audit(actor["id"], "user_group.created", group["id"], {"name": name, "owner_id": owner_id}, audit)
    return group


def list_owned(owner_id: str) -> list[dict[str, Any]]:
    return owned_groups_repo().list_owned(owner_id)


def members(group_id: str, owner_id: str) -> list[str]:
    repo = owned_groups_repo()
    with repo.transaction() as conn:
        _owned(conn, group_id, owner_id)
        return repo.member_ids(conn, group_id)


def add_members(group_id: str, owner_id: str, user_ids: Sequence[str], audit: dict | None = None) -> MembersOutcome:
    repo = owned_groups_repo()
    with repo.transaction() as conn:
        _owned(conn, group_id, owner_id)
        added, skipped = repo.add_members(conn, group_id, user_ids, owner_id)
    outcome = MembersOutcome(group_id, added=added, skipped=skipped)
    if added:
        _audit(owner_id, "user_group.member_added", group_id, {"user_ids": added, "count": len(added)}, audit)
    return outcome


def remove_members(group_id: str, owner_id: str, user_ids: Sequence[str], audit: dict | None = None) -> MembersOutcome:
    repo = owned_groups_repo()
    with repo.transaction() as conn:
        _owned(conn, group_id, owner_id)
        removed = repo.remove_members(conn, group_id, user_ids)
    outcome = MembersOutcome(group_id, removed=removed)
    if removed:
        _audit(owner_id, "user_group.member_removed", group_id, {"user_ids": removed, "count": len(removed)}, audit)
    return outcome


def delete(group_id: str, owner_id: str, audit: dict | None = None) -> None:
    repo = owned_groups_repo()
    with repo.transaction() as conn:
        group = _owned(conn, group_id, owner_id)
        repo.delete_group(conn, group_id)
    _audit(owner_id, "user_group.deleted", group_id, {"name": group["name"]}, audit)


def owned_count(owner_id: str) -> int:
    if not use_pg():
        return 0
    return owned_groups_repo().count_owned(owner_id)


def delete_all_for_owner(owner_id: str, actor_id: str) -> int:
    deleted = owned_groups_repo().delete_all_owned(owner_id)
    for group in deleted:
        _audit(actor_id, "user_group.deleted", group["id"], {"name": group["name"], "reason": "owner_deleted"}, None)
    return len(deleted)


def _owned(conn: Any, group_id: str, owner_id: str) -> dict:
    group = owned_groups_repo().get_owned(conn, group_id, owner_id)
    if group is None:
        raise OwnedGroupNotFound(group_id)
    return group


def _audit(actor_id: str, action: str, group_id: str, params: dict, audit: dict | None) -> None:
    log_safe(
        user_id=actor_id,
        action=action,
        resource=f"group:{group_id}",
        params={**params, "source": MEMBER_SOURCE, **(audit or {})},
    )


__all__ = [
    "MAX_MEMBERS_PER_CALL",
    "SWITCH",
    "TERM",
    "GroupNameTaken",
    "MembersOutcome",
    "OwnedGroupNotFound",
    "add_members",
    "create",
    "delete",
    "delete_all_for_owner",
    "list_owned",
    "members",
    "owned_count",
    "remove_members",
]
