from __future__ import annotations

import json
import logging
from typing import Any

logger = logging.getLogger(__name__)

MAX_NOTICE_TITLE_CHARS = 80


def deliver(user: str, payload: dict[str, Any]) -> bool:
    from app.notifications import coordination, inbox_envelope, notify_channel

    envelope = inbox_envelope(payload)
    if envelope is None:
        return False
    try:
        from src.repositories import notifications_inbox_repo

        added = notifications_inbox_repo().add(user_id=user, **envelope)
    except Exception:
        logger.warning("workflow notification for %s could not be stored", user, exc_info=True)
        return False
    if added is False:
        return True
    try:
        coordination().publish(notify_channel(user), json.dumps(payload))
    except Exception:
        logger.warning("workflow notification for %s stored but not pushed live", user, exc_info=True)
    return True


def store_in(conn: Any, user: str, payload: dict[str, Any]) -> bool:
    from app.notifications import inbox_envelope
    from src.repositories import notifications_inbox_repo

    envelope = inbox_envelope(payload)
    if envelope is None:
        raise ValueError("the workflow notification has no kind, title or event key")
    return notifications_inbox_repo().add_on(conn, user_id=user, **envelope)


def publish(user: str, payload: dict[str, Any]) -> None:
    from app.notifications import coordination, notify_channel

    try:
        coordination().publish(notify_channel(user), json.dumps(payload))
    except Exception:
        logger.warning("workflow notification for %s stored but not pushed live", user, exc_info=True)


def workflow_title(artifact_id: str) -> str | None:
    from app.notifications import clip_text

    try:
        from src.repositories import artifacts_repo

        raw = (artifacts_repo().get(artifact_id) or {}).get("title")
    except Exception:
        logger.warning("the title of workflow %s could not be read for a notice", artifact_id, exc_info=True)
        return None
    return clip_text(raw, MAX_NOTICE_TITLE_CHARS)


def workflow_url(artifact_id: str) -> str:
    from urllib.parse import quote

    return f"/workflows/{quote(str(artifact_id), safe='')}"
