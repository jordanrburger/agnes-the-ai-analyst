from __future__ import annotations

import logging
from typing import Any

from fastapi import HTTPException, Request

from app.auth.admin_gate import verified_admin_change
from app.coordination.base import CoordinationUnavailable
from app.coordination.factory import coordination

logger = logging.getLogger(__name__)

PERSON_OK_TTL_SECONDS = 600
REFUSAL_CODE = "person_approval_required"
PERSON_REQUIRED = "person_required"
ANSWER_CARD_HINT = "Only a person can answer an approval card. It waits for them."
SHARE_WITH_EVERYONE = "Sharing with everyone"
MAKE_PUBLIC = "Making an artifact public"
ASK_FOR_A_CARD = (
    "Run it as its own command or tool call, for example `agnes artifact share <id> --group Everyone` "
    "or the share tool, so the person gets an approval card. A script cannot do it on its own."
)
ASK_IN_WEB_UI = "Ask the person to do it in the web UI."
_AGENT_TOKEN_TYPES = frozenset({"agent_pat", "agent_session", "co_session"})


def _key(session_id: str, turn_id: str) -> str:
    return f"chat:critical_ok:{session_id}:{turn_id}"


def _open_turn_id(session_id: str) -> str | None:
    from app.chat.turn_context import read_turn

    turn = read_turn(session_id)
    return turn.turn_id if turn is not None and turn.is_open() is True and turn.turn_id else None


def grant_person_ok(session_id: str, turn_id: str) -> None:
    try:
        coordination().permit_add(_key(session_id, turn_id), ttl_s=PERSON_OK_TTL_SECONDS)
    except CoordinationUnavailable:
        logger.warning("critical action: could not record the person's OK for session %s", session_id)


def revoke_person_ok(session_id: str, turn_id: str) -> None:
    try:
        coordination().kv_delete(_key(session_id, turn_id))
    except CoordinationUnavailable:
        logger.warning("critical action: could not clear the person's OK for session %s", session_id)


def take_person_ok(session_id: str, turn_id: str | None = None) -> bool:
    turn_id = turn_id or _open_turn_id(session_id)
    if turn_id is None:
        return False
    try:
        return coordination().permit_take(_key(session_id, turn_id))
    except CoordinationUnavailable:
        logger.warning("critical action: no coordination backend; refusing session %s", session_id)
        return False


def is_agent_credential(request: Request, user: Any) -> bool:
    from app.auth.dependencies import credential_chat_session_id, credential_type, is_chat_session_credential
    from app.auth.session_principal import PRINCIPAL_TYPES

    return (
        isinstance(user, PRINCIPAL_TYPES)
        or is_chat_session_credential(request)
        or credential_chat_session_id(request) is not None
        or credential_type(request) in _AGENT_TOKEN_TYPES
    )


def is_person_credential(request: Request, user: Any) -> bool:
    from app.auth.dependencies import credential_type, is_mcp_connector_credential, non_interactive_credential_kind
    from src.service_accounts import is_person

    if is_agent_credential(request, user) or is_mcp_connector_credential(request) or not is_person(user):
        return False
    return non_interactive_credential_kind(request) is None or credential_type(request) == "pat"


def _refusal(what: str, hint: str) -> HTTPException:
    return HTTPException(
        status_code=403,
        detail={
            "code": REFUSAL_CODE,
            "message": f"{what} needs the person's explicit OK, and they have not given it for this call. {hint}",
        },
    )


def require_person_ok(request: Request, user: Any, *, what: str, resource: str, hint: str = ASK_FOR_A_CARD) -> None:
    from app.artifacts.access import human_id
    from app.auth.dependencies import credential_chat_session_id
    from app.chat import approval_level
    from src.audit_helpers import log_safe

    if not approval_level.enabled() or not is_agent_credential(request, user):
        return
    from app.auth.dependencies import _request_credential

    mark = verified_admin_change(request, _request_credential(request)[1], bound=True)
    if mark is not None and mark.get("policy") == "ask" and mark.get("approved") is True:
        return
    session_id = credential_chat_session_id(request)
    if session_id is not None and take_person_ok(session_id):
        return
    log_safe(
        user_id=human_id(user),
        action="critical_action.refused",
        resource=resource,
        params={"action": what, "session_id": session_id},
    )
    raise _refusal(what, hint)


def require_person_ok_to_publish(request: Request, user: Any, visibility: str | None, *, resource: str) -> None:
    from app.instance_config import artifacts_config

    if (visibility or artifacts_config()["default_visibility"]) == "public":
        require_person_ok(request, user, what=MAKE_PUBLIC, resource=resource)


__all__ = [
    "ASK_FOR_A_CARD",
    "ASK_IN_WEB_UI",
    "MAKE_PUBLIC",
    "ANSWER_CARD_HINT",
    "PERSON_OK_TTL_SECONDS",
    "PERSON_REQUIRED",
    "REFUSAL_CODE",
    "SHARE_WITH_EVERYONE",
    "grant_person_ok",
    "is_agent_credential",
    "is_person_credential",
    "require_person_ok",
    "require_person_ok_to_publish",
    "revoke_person_ok",
    "take_person_ok",
]
