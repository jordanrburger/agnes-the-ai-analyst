from __future__ import annotations

import logging

from app.auth.session_binding import _token_payload, acting_user_id, request_chat_session_id
from src.source_access.refusals import SourceAccessRefusal

logger = logging.getLogger(__name__)

ORIGINS: frozenset[str] = frozenset(
    {
        "session",
        "user_pat",
        "agent_pat",
        "service",
        "schedule",
        "slack",
        "slack_routed",
        "foreign_driver",
        "webhook",
        "artifact_watch",
    }
)
UNKNOWN_AGENT_API = "unknown_agent_api"
UNKNOWN_SLACK_THREAD = "unknown_slack_thread"
REFUSED_ORIGINS: frozenset[str] = frozenset(
    {
        "agent_pat",
        "service",
        "slack_routed",
        "foreign_driver",
        "webhook",
        "artifact_watch",
        UNKNOWN_AGENT_API,
        UNKNOWN_SLACK_THREAD,
    }
)

_REFUSAL_HINT = (
    "This conversation is driven by an agent API key or another service credential, not by "
    "one person. Reads under a person's own source identity are not available to it; start a "
    "new conversation as a signed-in user."
)
_SLACK_ROUTED_HINT = (
    "This Slack thread answers everyone in the channel as the agent's owner. Reads under a "
    "person's own source identity are not available to it; ask in a direct message instead."
)
_FOREIGN_DRIVER_HINT = (
    "Someone other than the person who started this conversation has driven it. Reads under a "
    "person's own source identity are not available in it any more; start a new conversation "
    "of your own."
)
_TRIGGER_HINT = (
    "This conversation was started by a webhook or an artifact watch, not by a person asking. "
    "Reads under a person's own source identity are not available to it; ask the question "
    "yourself in a new conversation."
)
_HINTS = {
    "webhook": _TRIGGER_HINT,
    "artifact_watch": _TRIGGER_HINT,
    "slack_routed": _SLACK_ROUTED_HINT,
    UNKNOWN_SLACK_THREAD: _SLACK_ROUTED_HINT,
    "foreign_driver": _FOREIGN_DRIVER_HINT,
}


def _get_session(session_id: str):
    from src.repositories import chat_session_repo

    return chat_session_repo().get_session(session_id)


def effective_origin(session) -> str | None:
    origin = getattr(session, "origin", None)
    if isinstance(origin, str) and origin:
        return origin
    surface = getattr(session, "surface", None)
    surface_value = getattr(surface, "value", surface)
    if surface_value == "api" and getattr(session, "agent_id", None):
        return UNKNOWN_AGENT_API
    if surface_value == "slack_thread":
        return UNKNOWN_SLACK_THREAD
    return None


def origin_for_credential(request, user) -> str:
    from src.source_access.principal import _is_service_credential

    typ = _token_payload(request).get("typ")
    if isinstance(user, dict):
        if typ == "agent_pat" or user.get("pat_kind") == "agent_pat" or user.get("token_type") == "agent_pat":
            return "agent_pat"
        if _is_service_credential(user):
            return "service"
        if typ == "pat" or user.get("token_type") == "pat":
            return "user_pat"
        return "session"
    if typ == "agent_pat":
        return "agent_pat"
    return "session"


def origin_for_request(request, user) -> str | None:
    parent_id = request_chat_session_id(request, user)
    if parent_id:
        return inherited_origin(parent_id)
    return origin_for_credential(request, user)


def inherited_origin(parent_session_id: str) -> str | None:
    parent = _get_session(parent_session_id)
    if parent is None:
        return UNKNOWN_AGENT_API
    return effective_origin(parent)


def assert_session_reads_as_person(request, user) -> None:
    assert_session_id_reads_as_person(request_chat_session_id(request, user), user)


def assert_session_id_reads_as_person(session_id: str | None, user) -> None:
    if not session_id:
        return
    session = _get_session(session_id)
    origin = UNKNOWN_AGENT_API if session is None else effective_origin(session)
    if origin in REFUSED_ORIGINS:
        hint = _HINTS.get(origin, _REFUSAL_HINT)
        raise SourceAccessRefusal(
            "principal_unresolvable", hint=hint, user_id=acting_user_id(user), session_origin=origin
        )


def mark_driven_by_agent_pat(session_id: str) -> None:
    _escalate(session_id, "agent_pat")


def mark_driven_by_foreign_principal(session_id: str) -> None:
    _escalate(session_id, "foreign_driver")


def _escalate(session_id: str, origin: str) -> None:
    from src.repositories import chat_session_repo

    chat_session_repo().escalate_origin(session_id, origin, keep=tuple(sorted(REFUSED_ORIGINS)))
