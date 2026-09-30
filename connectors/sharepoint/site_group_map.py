from __future__ import annotations

import logging
from typing import Any

from src.audit_helpers import log_safe
from src.repositories import source_connections_repo

logger = logging.getLogger(__name__)


def scrub_group_id(mapping: Any, group_id: str) -> dict[str, list[str]] | None:
    if not isinstance(mapping, dict):
        return None
    scrubbed: dict[str, list[str]] = {}
    changed = False
    for site_group, ids in mapping.items():
        if not isinstance(ids, list) or group_id not in ids:
            scrubbed[site_group] = ids
            continue
        changed = True
        remaining = [gid for gid in ids if gid != group_id]
        if remaining:
            scrubbed[site_group] = remaining
    return scrubbed if changed else None


def scrub_group_from_connections(group_id: str, *, actor_id: str | None = None) -> list[str]:
    repo = source_connections_repo()
    changed: list[str] = []
    for connection in repo.list("sharepoint"):
        config = connection.get("config") or {}
        mapping = config.get("acl_site_group_map")
        scrubbed = scrub_group_id(mapping, group_id)
        if scrubbed is None:
            continue
        repo.config_patch(connection["id"], {"acl_site_group_map": scrubbed})
        changed.append(connection["id"])
        log_safe(
            user_id=actor_id,
            action="sharepoint_connection.acl_site_group_map_scrubbed",
            resource=f"source_connection:{connection['id']}",
            params={
                "group_id": group_id,
                "site_groups_changed": sum(1 for ids in mapping.values() if isinstance(ids, list) and group_id in ids),
            },
            result="success",
        )
    return changed
