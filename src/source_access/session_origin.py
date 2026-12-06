from __future__ import annotations

import logging

from app.auth.session_binding import _token_payload, acting_user_id, request_chat_session_id
from src.source_access.refusals import SourceAccessRefusal

logger = logging.getLogger(__name__)

UNKNOWN_AGENT_API = "unknown_agent_api"
UNKNOWN_SLACK_THREAD = "unknown_slack_thread"
UNKNOWN_ORIGIN = "unknown"
AGENT_EXCHANGE_ORIGIN = "agent_exchange"
BRAIN_SCORE_ORIGIN = "brain_score"
ALLOWED_ORIGINS: frozenset[str] = frozenset(
    {"session", "user_pat", "schedule", "slack_dm", "teams_dm", AGENT_EXCHANGE_ORIGIN}
)
ORIGINS: frozenset[str] = frozenset(
    {
        *ALLOWED_ORIGINS,
        "agent_pat",
        "service",
        "slack_thread",
        "slack_routed",
        "teams_thread",
        "foreign_driver",
        "webhook",
        "artifact_watch",
        "shared",
        "channel",
        BRAIN_SCORE_ORIGIN,
        UNKNOWN_AGENT_API,
        UNKNOWN_SLACK_THREAD,
        UNKNOWN_ORIGIN,
    }
)
REFUSED_ORIGINS: frozenset[str] = ORIGINS - ALLOWED_ORIGINS
UNATTENDED_ORIGINS: frozenset[str] = frozenset(
    {"schedule", "webhook", "artifact_watch", "agent_pat", "service", AGENT_EXCHANGE_ORIGIN, UNKNOWN_AGENT_API}
)
LEGACY_SURFACE_ORIGINS: dict[str, str] = {
    "web": "session",
    "slack_dm": "slack_dm",
    "slack_thread": UNKNOWN_SLACK_THREAD,
    "teams_dm": "teams_dm",
    "teams_thread": "teams_thread",
    "api": UNKNOWN_ORIGIN,
    "channel": "channel",
}
_LEGACY_SLACK = "slack"

_REFUSAL_HINT = (
    "This conversation is driven by an agent API key or another service credential, not by "
    "one person. Reads under a person's own source identity are not available to it; start a "
    "new conversation as a signed-in user."
)
_SLACK_ROUTED_HINT = (
    "Everyone in this Slack channel reads this thread. Only data that every person on this instance may "
    "read is available in it, and reads under a person's own source identity are not; "
    "ask in a direct message instead."
)
_FOREIGN_DRIVER_HINT = (
    "Someone other than the person who started this conversation has driven it. Reads under a "
    "person's own source identity are not available in it any more; start a new conversation "
    "of your own."
)
_SLACK_THREAD_HINT = _SLACK_ROUTED_HINT
_TEAMS_THREAD_HINT = (
    "Everyone in this Teams channel or group chat reads this conversation. Only data that every person on "
    "this instance may read is available in it, and reads under a person's own source identity are not; "
    "ask in a 1:1 chat instead."
)
_SHARED_HINT = (
    "This conversation has been shared with someone else. Reads under a person's own source identity "
    "are not available in it any more; start a new conversation of your own."
)
_TRIGGER_HINT = (
    "This conversation was started by a webhook or an artifact watch, not by a person asking. "
    "Reads under a person's own source identity are not available to it; ask the question "
    "yourself in a new conversation."
)
_CHANNEL_HINT = (
    "Everyone in this channel reads this conversation. Reads under a person's own source identity "
    "are not available in it; ask the agent in a conversation of your own instead."
)
BRAIN_SCORE_HINT = (
    "This conversation is a Brain Score attempt run as another person. Reads under that person's own "
    "source identity are not available in it."
)
_HINTS = {
    BRAIN_SCORE_ORIGIN: BRAIN_SCORE_HINT,
    "channel": _CHANNEL_HINT,
    "webhook": _TRIGGER_HINT,
    "artifact_watch": _TRIGGER_HINT,
    "slack_routed": _SLACK_ROUTED_HINT,
    UNKNOWN_SLACK_THREAD: _SLACK_ROUTED_HINT,
    "slack_thread": _SLACK_THREAD_HINT,
    "teams_thread": _TEAMS_THREAD_HINT,
    "shared": _SHARED_HINT,
    "foreign_driver": _FOREIGN_DRIVER_HINT,
}


def _get_session(session_id: str):
    from src.repositories import chat_session_repo

    return chat_session_repo().get_session(session_id)


def _surface_value(session) -> str | None:
    surface = getattr(session, "surface", None)
    value = getattr(surface, "value", surface)
    return value if isinstance(value, str) else None


def effective_origin(session) -> str:
    origin = getattr(session, "origin", None)
    surface = _surface_value(session)
    if origin == _LEGACY_SLACK:
        return "slack_dm" if surface == "slack_dm" else "slack_thread"
    if isinstance(origin, str) and origin:
        return origin if origin in ORIGINS else UNKNOWN_ORIGIN
    if origin is not None:
        return UNKNOWN_ORIGIN
    if surface == "api" and getattr(session, "agent_id", None):
        return UNKNOWN_AGENT_API
    return LEGACY_SURFACE_ORIGINS.get(surface or "", UNKNOWN_ORIGIN)


def stored_origin(value: object) -> str | None:
    if value is None or value == "":
        return None
    if isinstance(value, str) and value in ORIGINS:
        return value
    return UNKNOWN_ORIGIN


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


def inherited_origin(parent_session_id: str) -> str:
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
    if origin not in ALLOWED_ORIGINS:
        hint = _HINTS.get(origin, _REFUSAL_HINT)
        raise SourceAccessRefusal(
            "principal_unresolvable", hint=hint, user_id=acting_user_id(user), session_origin=origin
        )


def mark_driven_by_agent_pat(session_id: str) -> None:
    _escalate(session_id, "agent_pat")


def mark_driven_by_foreign_principal(session_id: str, user_id: str | None = None) -> None:
    from src.repositories import chat_session_repo

    if not chat_session_repo().escalate_origin(
        session_id, "foreign_driver", keep=tuple(sorted(REFUSED_ORIGINS)), unless_private=True
    ):
        raise SourceAccessRefusal("session_private", user_id=user_id, session_id=session_id)


def _escalate(session_id: str, origin: str) -> None:
    from src.repositories import chat_session_repo

    chat_session_repo().escalate_origin(session_id, origin, keep=tuple(sorted(REFUSED_ORIGINS)))
