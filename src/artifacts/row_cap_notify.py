from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Any

logger = logging.getLogger(__name__)

KIND = "artifact_row_cap"


def event_key(artifact_id: str, query: str, version: Any) -> str:
    return f"{KIND}:{artifact_id}:{query}:{version}"


def announce(artifact: dict[str, Any] | None, queries: Sequence[str], version: Any) -> None:
    if not artifact or not queries:
        return
    for query in queries:
        try:
            _announce(artifact, query, version)
        except Exception:
            logger.warning(
                "artifacts: could not tell the owner of %s that query %s is over its row cap",
                artifact.get("id"),
                query,
                exc_info=True,
            )


def _announce(artifact: dict[str, Any], query: str, version: Any) -> None:
    from app.notifications import publish_notification

    owner = artifact.get("owner_user_id")
    if not owner:
        return
    artifact_id = str(artifact["id"])
    publish_notification(
        str(owner),
        {
            "kind": KIND,
            "title": f"Query '{query}' returns more rows than its row cap",
            "body": "Readers see an error instead of its numbers. Aggregate it, add a date filter, "
            "or ask an admin to raise the cap.",
            "event_key": event_key(artifact_id, query, version),
            "url": f"/artifacts/{artifact_id}#pd-data",
            "target_type": "artifact",
            "target_id": artifact_id,
        },
    )
