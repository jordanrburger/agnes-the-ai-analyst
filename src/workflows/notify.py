from __future__ import annotations

import json
import logging
from typing import Any

logger = logging.getLogger(__name__)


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
