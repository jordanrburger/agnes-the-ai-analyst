from __future__ import annotations

import logging
from collections.abc import Iterable
from datetime import datetime

from app.auth.pat_resolver import TELEMETRY_SCOPE, pat_is_expired
from src.repositories import access_token_repo, client_sessions_repo
from src.repository_errors import RequiresPostgresBackend

logger = logging.getLogger(__name__)


def enabled() -> bool:
    from app.switches import switch_value

    try:
        return bool(switch_value("telemetry_off_notice"))
    except Exception:
        logger.warning("telemetry_off_notice switch could not be read", exc_info=True)
        return False


def telemetry_token_holders(user_ids: Iterable[str]) -> set[str]:
    return {
        token["user_id"]
        for token in access_token_repo().list_for_users(list(user_ids), include_revoked=False)
        if token.get("scopes") == TELEMETRY_SCOPE and not pat_is_expired(token)
    }


def _received_telemetry(user_ids: list[str], since: datetime) -> set[str]:
    try:
        last = client_sessions_repo().last_telemetry_by_owner(user_ids)
    except RequiresPostgresBackend:
        return set()
    return {user_id for user_id, at in last.items() if at is not None and at >= since}


def upload_only(user_ids: Iterable[str], since: datetime) -> dict[str, bool] | None:
    if not enabled():
        return None
    ids = [user_id for user_id in dict.fromkeys(user_ids) if user_id]
    try:
        received = _received_telemetry(ids, since)
        holders = telemetry_token_holders(user_id for user_id in ids if user_id not in received)
        return {user_id: user_id not in received and user_id not in holders for user_id in ids}
    except Exception:
        logger.warning("telemetry token lookup failed", exc_info=True)
        return None
