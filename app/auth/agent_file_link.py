from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from app.instance_config import get_value

AGENT_FILE_LINK_TYP = "agent_file_link"

DEFAULT_FILE_LINK_TTL_S = 600
MIN_FILE_LINK_TTL_S = 60
MAX_FILE_LINK_TTL_S = 86400


def file_link_ttl_s() -> int:
    raw = get_value("agent_runtime", "file_link_ttl_s", default=DEFAULT_FILE_LINK_TTL_S)
    try:
        ttl = int(raw)
    except (TypeError, ValueError):
        ttl = DEFAULT_FILE_LINK_TTL_S
    return max(MIN_FILE_LINK_TTL_S, min(MAX_FILE_LINK_TTL_S, ttl))


def mint_file_link_token(
    *,
    user_id: str,
    email: str,
    session_id: str,
    path: str,
    parent_token_id: str | None = None,
    anchor_claims: dict[str, Any] | None = None,
) -> tuple[str, datetime]:
    from app.auth.jwt import create_access_token
    from app.auth.pat_resolver import PARENT_TOKEN_ID_CLAIM

    ttl = file_link_ttl_s()
    expires_at = datetime.now(UTC) + timedelta(seconds=ttl)
    claims: dict[str, Any] = {"sid": session_id, "path": path}
    if parent_token_id:
        claims[PARENT_TOKEN_ID_CLAIM] = parent_token_id
    claims.update(anchor_claims or {})
    token = create_access_token(
        user_id=user_id,
        email=email,
        expires_delta=timedelta(seconds=ttl),
        typ=AGENT_FILE_LINK_TYP,
        extra_claims=claims,
    )
    return token, expires_at


def file_link_parent_alive(claims: dict[str, Any], owner: dict[str, Any]) -> bool:
    from app.auth.pat_resolver import (
        PARENT_TOKEN_ID_CLAIM,
        credential_anchor_refusal,
        lineage_refusal,
        pat_is_expired,
        token_ancestry,
    )
    from src.repositories import access_token_repo

    if credential_anchor_refusal(owner, claims, check_expiry=False):
        return False
    ancestry = token_ancestry(claims)
    if ancestry is None or lineage_refusal(access_token_repo(), ancestry):
        return False
    parent_id = claims.get(PARENT_TOKEN_ID_CLAIM)
    if not parent_id:
        return True
    parent = access_token_repo().get_by_id(parent_id)
    if not parent or parent.get("revoked_at") is not None or pat_is_expired(parent):
        return False
    return _parent_agent_alive(parent.get("agent_id"))


def _parent_agent_alive(agent_id: str | None) -> bool:
    if not agent_id:
        return True
    from src.repositories import agents_repo

    agent = agents_repo().get_by_id(agent_id)
    return bool(agent) and agent.get("deleted_at") is None


def verify_file_link_token(token: str) -> dict[str, Any] | None:
    from app.auth.jwt import verify_token

    payload = verify_token(token)
    if not payload or payload.get("typ") != AGENT_FILE_LINK_TYP:
        return None
    if not payload.get("exp"):
        return None
    if not all(isinstance(payload.get(k), str) and payload.get(k) for k in ("sub", "email", "sid", "path")):
        return None
    return payload


def file_link_expired(token: str) -> bool:
    from app.auth.jwt import verify_token_allow_expired

    payload = verify_token_allow_expired(token)
    if not payload or payload.get("typ") != AGENT_FILE_LINK_TYP:
        return False
    exp = payload.get("exp")
    if not isinstance(exp, (int, float)):
        return False
    if not all(isinstance(payload.get(k), str) and payload.get(k) for k in ("sub", "email", "sid", "path")):
        return False
    return exp < datetime.now(UTC).timestamp()
