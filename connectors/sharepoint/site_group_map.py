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
        connection_id = connection["id"]
        site_groups_changed = 0

        def transform(mapping: Any) -> dict[str, list[str]] | None:
            nonlocal site_groups_changed
            scrubbed = scrub_group_id(mapping, group_id)
            if scrubbed is not None:
                site_groups_changed = sum(1 for ids in mapping.values() if isinstance(ids, list) and group_id in ids)
            return scrubbed

        try:
            updated = repo.config_transform_key(connection_id, "acl_site_group_map", transform)
        except Exception:
            logger.exception(
                "could not scrub deleted group %s from the site-group map of connection %s", group_id, connection_id
            )
            continue
        if updated is None:
            continue
        changed.append(connection_id)
        log_safe(
            user_id=actor_id,
            action="sharepoint_connection.acl_site_group_map_scrubbed",
            resource=f"source_connection:{connection_id}",
            params={"group_id": group_id, "site_groups_changed": site_groups_changed},
            result="success",
        )
    return changed
