from __future__ import annotations

from dataclasses import dataclass

from app.auth.session_principal import AgentPrincipal, DataAppViewerPrincipal


@dataclass(frozen=True)
class HumanCaller:
    user_id: str
    email: str | None
    agent_scope: object | None = None


def _from_user_dict(user: dict) -> HumanCaller | None:
    user_id = user.get("id")
    if not isinstance(user_id, str) or not user_id:
        return None
    agent_scope = user.get("pat_scope") if user.get("pat_kind") == "agent_pat" else None
    return HumanCaller(user_id=user_id, email=user.get("email"), agent_scope=agent_scope)


def resolve_human_caller(principal: object) -> HumanCaller | None:
    if isinstance(principal, AgentPrincipal):
        if principal.channel_answer or not principal.caller_user_id:
            return None
        return HumanCaller(
            user_id=principal.caller_user_id,
            email=principal.caller_email,
            agent_scope=principal.intersection,
        )
    if isinstance(principal, DataAppViewerPrincipal):
        if not principal.viewer_user_id:
            return None
        return HumanCaller(user_id=principal.viewer_user_id, email=principal.viewer_email)
    if isinstance(principal, dict):
        return _from_user_dict(principal)
    return None
