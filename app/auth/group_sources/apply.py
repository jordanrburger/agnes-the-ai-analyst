from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from datetime import datetime
from typing import Any

from app.auth.group_sources.types import (
    AdminGroupReport,
    ExternalGroup,
    FetchResult,
    Groups,
    Unavailable,
    UserGone,
)

logger = logging.getLogger(__name__)

EnsureGroup = Callable[[ExternalGroup], dict[str, Any] | None]


def owned_ensure(source: str, added_by: str) -> EnsureGroup:
    from src.repositories import user_groups_repo

    groups = user_groups_repo()

    def ensure(group: ExternalGroup) -> dict[str, Any] | None:
        row = groups.ensure(group.key, description=group.label, created_by=added_by)
        if row.get("created_by") != added_by:
            logger.warning("%s: group %s exists but was not created by this source; skipped", source, group.key)
            return None
        return row

    return ensure


def _admin_group_id(result: Groups, admin_key: str | None, user_id: str) -> str | None:
    return mapped_admin_group_id((group.key for group in result.groups), admin_key, user_id)


def mapped_admin_group_id(keys: Iterable[str], admin_key: str | None, user_id: str) -> str | None:
    if not admin_key or admin_key not in set(keys):
        return None
    from src.db import SYSTEM_ADMIN_GROUP
    from src.repositories import user_groups_repo, users_repo

    account = users_repo().get_by_id(user_id)
    if not account or (account.get("kind") or "human") != "human":
        return None
    admin = user_groups_repo().get_by_name(SYSTEM_ADMIN_GROUP)
    if admin is None:
        logger.warning("the %s group does not exist; the admin group maps to nothing", SYSTEM_ADMIN_GROUP)
        return None
    return admin["id"]


def admin_report_from_member_groups(admin_group: str, groups: Iterable[tuple[str, str, bool]]) -> AdminGroupReport:
    hit = next(((name, mirrored) for gid, name, mirrored in groups if gid == admin_group), None)
    if hit is None:
        return AdminGroupReport(admin_group, "", None, None, False, "")
    name, mirrored = hit
    return AdminGroupReport(admin_group, name, None, mirrored, True, "" if mirrored else "admin_group_skipped")


def apply_fetch(
    source: str,
    added_by: str,
    user_id: str,
    result: FetchResult,
    fetch_started_at: datetime,
    ensure: EnsureGroup | None = None,
    admin_key: str | None = None,
) -> str:
    from src.repositories import group_sync_state_repo, user_groups_repo

    repo = group_sync_state_repo()
    if isinstance(result, Unavailable):
        repo.record(user_id, source, f"unavailable:{result.reason}", applied=False)
        return "unavailable"
    if isinstance(result, UserGone):
        outcome = "conflict" if result.conflict else "user_gone"
        if not repo.apply_snapshot(user_id, source, [], fetch_started_at, added_by):
            return "superseded"
        repo.record(user_id, source, outcome, applied=True)
        return outcome
    groups = user_groups_repo()
    ensure_group = ensure or owned_ensure(source, added_by)
    group_ids: list[str] = []
    relabel: list[tuple[str, str]] = []
    for group in result.groups:
        row = ensure_group(group)
        if row is None:
            continue
        if row.get("created_by") == added_by and (row.get("description") or "") != group.label:
            relabel.append((row["id"], group.label))
        group_ids.append(row["id"])
    admin_id = _admin_group_id(result, admin_key, user_id)
    if admin_id is not None:
        group_ids.append(admin_id)
    if not repo.apply_snapshot(user_id, source, group_ids, fetch_started_at, added_by):
        return "superseded"
    for group_id, label in relabel:
        groups.update(group_id, description=label)
    repo.record(user_id, source, "applied", applied=True)
    return "applied"
