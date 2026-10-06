from __future__ import annotations

import logging
from datetime import datetime

from app.auth.group_sources.types import FetchResult, Unavailable, UserGone

logger = logging.getLogger(__name__)


def apply_fetch(source: str, added_by: str, user_id: str, result: FetchResult, fetch_started_at: datetime) -> str:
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
    group_ids: list[str] = []
    relabel: list[tuple[str, str]] = []
    for group in result.groups:
        row = groups.ensure(group.key, description=group.label, created_by=added_by)
        if row.get("created_by") != added_by:
            logger.warning("%s: group %s exists but was not created by this source; skipped", source, group.key)
            continue
        if (row.get("description") or "") != group.label:
            relabel.append((row["id"], group.label))
        group_ids.append(row["id"])
    if not repo.apply_snapshot(user_id, source, group_ids, fetch_started_at, added_by):
        return "superseded"
    for group_id, label in relabel:
        groups.update(group_id, description=label)
    repo.record(user_id, source, "applied", applied=True)
    return "applied"
