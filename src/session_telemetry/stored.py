from __future__ import annotations

import logging
from collections.abc import Iterable

from src.repositories import RequiresPostgresBackend, client_sessions_repo
from src.session_telemetry.legacy_turns import legacy_turns

logger = logging.getLogger(__name__)


def find_stored_session(legacy_key: str) -> dict | None:
    try:
        return client_sessions_repo().find_by_legacy_key(legacy_key)
    except RequiresPostgresBackend:
        return None


def stored_session_turns(session: dict, through_key: str | None = None) -> list[dict]:
    rows = client_sessions_repo().events(session["id"])
    if through_key is not None:
        keys = [row["event_key"] for row in rows]
        rows = rows[: keys.index(through_key) + 1] if through_key in keys else []
    return legacy_turns(
        rows,
        client_session_id=session["client_session_id"],
        client=session["client"],
    )


def owned_stored_session(legacy_keys: Iterable[str], user_id: str) -> dict | None:
    for key in legacy_keys:
        session = find_stored_session(key)
        if session is not None and str(session.get("owner_user_id") or "") == str(user_id):
            return session
    return None


def owned_stored_keys(legacy_keys: Iterable[str], user_id: str) -> set[str]:
    keys = [key for key in legacy_keys if key]
    if not keys:
        return set()
    try:
        owners = client_sessions_repo().owners_by_legacy_key(keys)
    except RequiresPostgresBackend:
        return set()
    except Exception:
        logger.warning("stored sessions: owner lookup failed", exc_info=True)
        return set()
    return {key for key, row in owners.items() if str(row.get("owner_user_id") or "") == str(user_id)}
