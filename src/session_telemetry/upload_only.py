from __future__ import annotations

import logging
from collections.abc import Iterable

from app.auth.pat_resolver import TELEMETRY_SCOPE, pat_is_expired
from src.repositories import access_token_repo

logger = logging.getLogger(__name__)


def enabled() -> bool:
    from app.switches import switch_value

    try:
        return bool(switch_value("telemetry_off_notice"))
    except Exception:
        logger.warning("telemetry_off_notice switch could not be read", exc_info=True)
        return False


def holds_telemetry_token(user_id: str) -> bool:
    return any(
        token.get("scopes") == TELEMETRY_SCOPE and not pat_is_expired(token)
        for token in access_token_repo().list_for_user(user_id, include_revoked=False)
    )


def upload_only(user_ids: Iterable[str]) -> dict[str, bool] | None:
    if not enabled():
        return None
    try:
        return {user_id: not holds_telemetry_token(user_id) for user_id in dict.fromkeys(user_ids) if user_id}
    except Exception:
        logger.warning("telemetry token lookup failed", exc_info=True)
        return None
