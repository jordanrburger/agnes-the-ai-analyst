"""Resolve Claude Enterprise Analytics API settings from a ``source_connections`` row."""

from __future__ import annotations

import logging
from datetime import date
from typing import Any

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://api.anthropic.com"
DEFAULT_BACKFILL_DAYS = 30
DEFAULT_REFRESH_DAYS = 2
MIN_BACKFILL_FROM = date(2026, 1, 1)


def resolve_claude_enterprise_settings() -> dict[str, Any] | None:
    """The default ``claude_enterprise`` connection's settings, or ``None`` when no
    connection is registered or its key is not stored yet.

    The key is read from the vault on every call, so an admin rotating it needs no restart.
    """
    from src.connection_resolver import resolve_source_connection, resolve_token

    connection = resolve_source_connection("claude_enterprise")
    if not connection:
        return None
    api_key = resolve_token(connection)
    if not api_key:
        return None
    config = connection.get("config") or {}
    return {
        "api_key": api_key,
        "base_url": str(config.get("base_url") or DEFAULT_BASE_URL).rstrip("/"),
        "backfill_days": int(config.get("backfill_days") or DEFAULT_BACKFILL_DAYS),
        "refresh_days": int(config.get("refresh_days") or DEFAULT_REFRESH_DAYS),
        "connection_id": connection["id"],
    }
