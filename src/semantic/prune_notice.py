from __future__ import annotations

import logging
from typing import Optional

logger = logging.getLogger(__name__)

NOTICE_KIND = "semantic_sync_prune_skipped"
NOTICE_URL = "/admin/semantic-layer"


def _event_key(source: str, source_ref: Optional[str]) -> str:
    return f"{NOTICE_KIND}:{source}/{source_ref or '_'}"


def notify_prune_skipped(source: str, source_ref: Optional[str], *, reason: str, name: Optional[str] = None) -> None:
    try:
        from app.notifications import admin_recipients, publish_notification

        label = f"{source}/{source_ref}" if source_ref else source
        shown = name or label
        payload = {
            "kind": NOTICE_KIND,
            "event_key": _event_key(source, source_ref),
            "title": f"Semantic sync of {shown} kept all stored models",
            "body": f"{reason} Nothing was removed or changed for the stored models, their data package links and grants.",
            "url": NOTICE_URL,
            "target_type": "semantic_source",
            "target_id": label,
        }
        for recipient in admin_recipients():
            publish_notification(recipient["id"], payload, reopen=True)
    except Exception:
        logger.warning("semantic prune notice failed for %s/%s", source, source_ref, exc_info=True)


def resolve_prune_skipped(source: str, source_ref: Optional[str]) -> None:
    try:
        from app.notifications import resolve_notifications

        resolve_notifications(_event_key(source, source_ref), "A later sync ran without problems")
    except Exception:
        logger.warning("semantic prune notice resolve failed for %s/%s", source, source_ref, exc_info=True)
