from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy.engine import Connection

from src.audit_helpers import log_safe
from src.policy_required_identity import InvalidRequiredIdentity, normalize_required_identity
from src.powerbi_sync.names import SYNC_CREATOR, InvalidSyncGroupName, SyncGroupName, parse_sync_group_name
from src.repositories import powerbi_sync_groups_repo, sync_writer_watermarks_repo
from src.repositories.powerbi_sync_groups_pg import MEMBER_SOURCE
from src.repositories.sync_writer_watermarks_pg import ReadTimeInFuture, StaleReadTime


class SyncGroupRefused(Exception):
    def __init__(self, status: int, code: str, message: str, **extra: Any):
        self.status = status
        self.code = code
        self.message = message
        self.extra = extra
        super().__init__(message)


@dataclass(frozen=True)
class GroupMembers:
    name: str
    members: Sequence[str]
    description: str | None = None


@dataclass
class GroupOutcome:
    name: str
    group_id: str | None = None
    created: bool = False
    deleted: bool = False
    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    unmatched: int = 0


def list_groups(owner_id: str) -> list[dict[str, Any]]:
    return powerbi_sync_groups_repo().list_owned(owner_id)


def remove_members(
    owner_id: str,
    read_at: datetime,
    identity: str,
    groups: Sequence[GroupMembers],
    context: Mapping[str, str] | None = None,
) -> list[GroupOutcome]:
    repo = powerbi_sync_groups_repo()
    with repo.transaction() as conn:
        existing = _open_write(conn, owner_id, read_at, [g.name for g in groups])
        people = _resolve(conn, identity, groups)
        outcomes = []
        for group in groups:
            outcome = GroupOutcome(group.name, unmatched=_unmatched(group, people))
            row = existing.get(group.name)
            if row is not None:
                keep = {people[m] for m in _subjects(group) if m in people}
                outcome.group_id = row["id"]
                outcome.removed = sorted(repo.member_ids(conn, row["id"]) - keep)
                repo.remove_members(conn, row["id"], outcome.removed)
            outcomes.append(outcome)
    _audit(owner_id, read_at, outcomes, context)
    return outcomes


def add_members(
    owner_id: str,
    read_at: datetime,
    identity: str,
    groups: Sequence[GroupMembers],
    context: Mapping[str, str] | None = None,
) -> list[GroupOutcome]:
    repo = powerbi_sync_groups_repo()
    with repo.transaction() as conn:
        existing = _open_write(conn, owner_id, read_at, [g.name for g in groups])
        people = _resolve(conn, identity, groups)
        outcomes = []
        for group in groups:
            outcome = GroupOutcome(group.name, unmatched=_unmatched(group, people))
            row = existing.get(group.name)
            if row is None:
                outcome.group_id = repo.create_group(conn, group.name, group.description)
                outcome.created = True
                current: set[str] = set()
            else:
                outcome.group_id = row["id"]
                current = repo.member_ids(conn, row["id"])
            wanted = {people[m] for m in _subjects(group) if m in people}
            outcome.added = sorted(wanted - current)
            repo.add_members(conn, outcome.group_id, outcome.added, owner_id)
            outcomes.append(outcome)
    _audit(owner_id, read_at, outcomes, context)
    return outcomes


def delete_groups(
    owner_id: str, read_at: datetime, names: Sequence[str], context: Mapping[str, str] | None = None
) -> list[GroupOutcome]:
    repo = powerbi_sync_groups_repo()
    with repo.transaction() as conn:
        existing = _open_write(conn, owner_id, read_at, names)
        outcomes = []
        for name in names:
            outcome = GroupOutcome(name)
            row = existing.get(name)
            if row is not None:
                outcome.group_id = row["id"]
                repo.delete_group(conn, row["id"])
                outcome.deleted = True
            outcomes.append(outcome)
    _audit(owner_id, read_at, outcomes, context)
    return outcomes


def owned_group_count(owner_id: str) -> int:
    return powerbi_sync_groups_repo().count_owned(owner_id)


def delete_all_for_owner(owner_id: str, actor_id: str) -> int:
    deleted = powerbi_sync_groups_repo().delete_all_owned(owner_id)
    for group in deleted:
        log_safe(
            user_id=actor_id,
            action="user_group.deleted",
            resource=f"group:{group['id']}",
            params={"name": group["name"], "source": MEMBER_SOURCE, "owner_id": owner_id, "reason": "owner_deleted"},
        )
    return len(deleted)


def _open_write(conn: Connection, owner_id: str, read_at: datetime, names: Sequence[str]) -> dict[str, dict[str, Any]]:
    parsed = [_parse(name) for name in names]
    repeated = sorted(name for name, count in Counter(names).items() if count > 1)
    if repeated:
        raise SyncGroupRefused(422, "sync_group_name_repeated", "Each group may appear once per call.", names=repeated)
    try:
        sync_writer_watermarks_repo().claim_read_time(conn, owner_id, read_at)
    except StaleReadTime as exc:
        raise SyncGroupRefused(
            409,
            "stale_read_time",
            "A newer sync run already wrote with a later Power BI read time; this write is refused.",
            last_read_at=exc.last_read_at.isoformat(),
        ) from exc
    except ReadTimeInFuture as exc:
        raise SyncGroupRefused(422, "read_time_in_future", str(exc)) from exc
    except ValueError as exc:
        raise SyncGroupRefused(422, "read_time_invalid", str(exc)) from exc
    repo = powerbi_sync_groups_repo()
    owners = repo.claim_models(conn, owner_id, {p.model_id for p in parsed})
    foreign = sorted(p.name for p in parsed if owners.get(p.model_id) != owner_id)
    existing = repo.groups_by_names(conn, [p.name for p in parsed])
    foreign += sorted(name for name, row in existing.items() if row.get("created_by") != SYNC_CREATOR)
    if foreign:
        raise SyncGroupRefused(
            409,
            "sync_group_not_owned",
            "These groups belong to another owner, so this account may not write them.",
            names=sorted(set(foreign)),
        )
    return existing


def _parse(name: str) -> SyncGroupName:
    try:
        return parse_sync_group_name(name)
    except InvalidSyncGroupName as exc:
        raise SyncGroupRefused(422, "sync_group_name_invalid", str(exc), name=name) from exc


def _resolve(conn: Connection, identity: str, groups: Sequence[GroupMembers]) -> dict[str, str]:
    try:
        provider_type, _, tenant_id = normalize_required_identity(identity).partition(":")
    except InvalidRequiredIdentity as exc:
        raise SyncGroupRefused(422, "identity_invalid", str(exc)) from exc
    subjects = {m for group in groups for m in _subjects(group)}
    return powerbi_sync_groups_repo().resolve_people(conn, provider_type, tenant_id, subjects)


def _subjects(group: GroupMembers) -> set[str]:
    return {m.strip().lower() for m in group.members if m and m.strip()}


def _unmatched(group: GroupMembers, people: dict[str, str]) -> int:
    return len(_subjects(group) - people.keys())


def _audit(
    owner_id: str, read_at: datetime, outcomes: Sequence[GroupOutcome], context: Mapping[str, str] | None = None
) -> None:
    for outcome in outcomes:
        resource = f"group:{outcome.group_id}"
        base = {"name": outcome.name, "source": MEMBER_SOURCE, "read_at": read_at.isoformat(), **(context or {})}
        if outcome.created:
            log_safe(user_id=owner_id, action="user_group.created", resource=resource, params=base)
        if outcome.deleted:
            log_safe(user_id=owner_id, action="user_group.deleted", resource=resource, params=base)
        if outcome.added:
            log_safe(
                user_id=owner_id,
                action="user_group.member_added",
                resource=resource,
                params={**base, "user_ids": outcome.added, "count": len(outcome.added)},
            )
        if outcome.removed:
            log_safe(
                user_id=owner_id,
                action="user_group.member_removed",
                resource=resource,
                params={**base, "user_ids": outcome.removed, "count": len(outcome.removed)},
            )
