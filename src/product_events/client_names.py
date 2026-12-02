from __future__ import annotations

import hashlib
import logging
import sys
from datetime import UTC, datetime
from typing import Any

from src.product_events.schema import MAX_ATTR_CHARS, normalise_client, normalise_client_version

logger = logging.getLogger(__name__)


def available() -> bool:
    try:
        from src.repositories import use_pg

        return bool(use_pg())
    except Exception:
        logger.debug("MCP client names: could not tell the app-state backend", exc_info=True)
        return False


def _pat_key(raw: str) -> str:
    return f"pat:{hashlib.sha256(raw.encode('utf-8')).hexdigest()}"


def credential_key_for_token(raw: str) -> str:
    row: Any = None
    try:
        from src.repositories import oauth_clients_repo

        row = oauth_clients_repo().get_access_token(raw)
    except Exception:
        logger.debug("product events: oauth token lookup failed", exc_info=True)
    if row and row.get("client_id"):
        return f"oauth:{row['client_id']}:{row.get('subject')}"
    return _pat_key(raw)


def current_credential_key() -> str | None:
    try:
        from mcp.server.auth.middleware.auth_context import get_access_token

        access = get_access_token()
        if access is not None and access.token:
            from app.auth.mcp_oauth import AGNES_PAT_CLIENT_ID

            if access.client_id == AGNES_PAT_CLIENT_ID:
                return _pat_key(access.token)
            return f"oauth:{access.client_id}:{getattr(access, 'subject', None)}"
        sse = sys.modules.get("app.api.mcp_http")
        raw = sse._current_token.get() if sse is not None else ""
        if raw:
            return credential_key_for_token(raw)
    except Exception:
        logger.debug("product events: no credential key for this context", exc_info=True)
    return None


def remember(
    *,
    credential_key: str,
    client_name: str | None,
    client_version: str | None,
    user_agent: str | None,
) -> bool:
    try:
        from src.product_events import emit
        from src.repositories import product_events_repo

        if not available():
            return False
        agent = None
        if emit.enabled():
            agent = (user_agent or "")[:MAX_ATTR_CHARS] or None
        product_events_repo().upsert_client_name(
            credential_key=credential_key,
            client_name=normalise_client(client_name, user_agent),
            client_version=normalise_client_version(client_version),
            user_agent=agent,
            now=datetime.now(UTC),
        )
        return True
    except Exception:
        logger.warning("product events: could not remember the MCP client name", exc_info=True)
        return False


def lookup(credential_key: str) -> dict[str, Any] | None:
    try:
        from src.repositories import product_events_repo

        if not available():
            return None
        return product_events_repo().client_name_for(credential_key)
    except Exception:
        logger.warning("product events: could not read the MCP client name", exc_info=True)
        return None
