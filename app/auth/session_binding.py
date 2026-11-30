from __future__ import annotations

from types import SimpleNamespace

CARRIED_SESSION_CLAIM = "driving_chat_session_id"


def _token_payload(request) -> dict:
    state = getattr(request, "state", None)
    payload = getattr(state, "token_payload", None) if state is not None else None
    return payload if isinstance(payload, dict) else {}


def request_chat_session_id(request, user) -> str | None:
    from app.auth.session_principal import AgentPrincipal, ChannelAnswerPrincipal, DataAppViewerPrincipal

    if isinstance(user, (AgentPrincipal, ChannelAnswerPrincipal)):
        return user.session_id or None
    if isinstance(user, DataAppViewerPrincipal):
        return user.chat_session_id or None
    payload = _token_payload(request)
    for key in ("chat_session_id", CARRIED_SESSION_CLAIM):
        claim = payload.get(key)
        if isinstance(claim, str) and claim:
            return claim
    state = getattr(request, "state", None)
    stashed = getattr(state, "chat_session_id", None) if state is not None else None
    return stashed if isinstance(stashed, str) and stashed else None


def session_context(session_id: str) -> SimpleNamespace:
    return SimpleNamespace(state=SimpleNamespace(token_payload={}, chat_session_id=session_id))


def drives_another_session(request, user, session_id: str) -> bool:
    bound = request_chat_session_id(request, user)
    return bool(bound) and bound != session_id


def acting_user_id(user) -> str | None:
    from app.auth.session_principal import AgentPrincipal, DataAppViewerPrincipal

    if isinstance(user, AgentPrincipal):
        return user.caller_user_id or None
    if isinstance(user, DataAppViewerPrincipal):
        return user.viewer_user_id or None
    if isinstance(user, dict):
        value = user.get("id")
        return value if isinstance(value, str) and value else None
    return None
