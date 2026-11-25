from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

logger = logging.getLogger(__name__)


def age_seconds(stamp: str | None) -> int | None:
    if not stamp:
        return None
    return int((datetime.now(UTC) - datetime.fromisoformat(stamp)).total_seconds())


def log_event(connection_id: str, drive_id: str, event: str, level: int = logging.INFO, **fields: Any) -> None:
    logger.log(
        level,
        "sharepoint content delta: %s connection=%s drive=%s %s",
        event,
        connection_id,
        drive_id,
        " ".join(f"{key}={value}" for key, value in fields.items()),
    )
