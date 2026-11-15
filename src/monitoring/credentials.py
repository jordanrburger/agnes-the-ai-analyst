from __future__ import annotations

from typing import Any

from fastapi import HTTPException, Request


def require_monitoring_credential(request: Request | None, user: Any) -> Any:
    from app.auth.dependencies import (
        credential_chat_session_id,
        is_chat_session_credential,
        is_mcp_connector_credential,
        is_person_token_payload,
    )
    from app.auth.run_identity import agent_is_paused, session_run_is_yielded
    from app.auth.session_principal import AgentPrincipal, PRINCIPAL_TYPES
    from src.agent_action_policy import is_action_mode_session
    from src.agent_scope_intersection import agent_is_passthrough
    from src.repositories import agents_repo, chat_session_repo
    from src.service_accounts import is_person

    refused = HTTPException(
        403,
        detail={
            "error": "monitoring_credential_required",
            "message": "Use your own sign-in, personal access token, MCP connection or an owned agent with full access.",
        },
    )
    if isinstance(user, AgentPrincipal):
        if user.action_mode:
            raise refused
        return user
    if isinstance(user, PRINCIPAL_TYPES) or not isinstance(user, dict) or not is_person(user) or request is None:
        raise refused
    if user.get("token_type") == "keboola_token":
        raise refused
    payload = getattr(request.state, "token_payload", None)
    if not isinstance(payload, dict):
        raise refused
    if is_chat_session_credential(request) or payload.get("chat_session_id"):
        if payload.get("typ") not in (None, "session") or payload.get("scope") != "chat":
            raise refused
        session_id = credential_chat_session_id(request)
        if not session_id or session_id != payload.get("chat_session_id"):
            raise refused
        session = chat_session_repo().get_session(session_id)
        if (
            session is None
            or session.user_email != user.get("email")
            or session.is_co_session
            or session.channel_thread_id
            or is_action_mode_session(session)
            or session_run_is_yielded(session_id)
        ):
            raise refused
        agent = agents_repo().get_by_id(session.agent_id) if session.agent_id else None
        if (
            not agent
            or agent.get("owner_user_id") != user.get("id")
            or agent.get("deleted_at") is not None
            or agent.get("status") != "ready"
            or agent_is_paused(agent["id"])
            or not agent_is_passthrough(agent)
        ):
            raise refused
        return user
    if is_person_token_payload(payload) or is_mcp_connector_credential(request):
        return user
    raise refused
