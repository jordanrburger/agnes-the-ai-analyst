from __future__ import annotations

import logging
from datetime import date
from typing import Any

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://api.anthropic.com"
DEFAULT_BACKFILL_DAYS = 30
DEFAULT_REFRESH_DAYS = 2
MIN_BACKFILL_FROM = date(2026, 1, 1)


def resolve_claude_enterprise_settings(connection_id: str | None = None) -> dict[str, Any] | None:
    from src.connection_resolver import resolve_connection
    from src.repositories import connection_secrets_repo

    connection = resolve_connection("claude_enterprise", connection_id)
    if not connection:
        return None
    api_key = connection_secrets_repo().get(connection["id"])
    if not api_key:
        return None
    config = connection.get("config") or {}
    return {
        "api_key": api_key,
        "base_url": DEFAULT_BASE_URL,
        "backfill_days": int(config.get("backfill_days") or DEFAULT_BACKFILL_DAYS),
        "refresh_days": int(config.get("refresh_days") or DEFAULT_REFRESH_DAYS),
        "connection_id": connection["id"],
    }
