from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from fastapi import Depends, HTTPException, Request

from app.api.mcp_policy import CallerAuthority, agent_call_authority
from app.auth.dependencies import get_current_user
from app.auth.pat_resolver import agent_id_from_request
from app.auth.session_principal import (
    PRINCIPAL_TYPES,
    AgentPrincipal,
    ChannelAnswerPrincipal,
    DataAppViewerPrincipal,
)
from src.repositories import chat_session_repo, wallet_repo
from src.wallet.funding import UnknownSession, funding_user_id_for_session
from src.wallet.refusals import Refusal


@dataclass(frozen=True)
class WalletCaller:
    user_id: str
    agent_id: str | None
    spender_user_id: str | None
    human: bool
    session_id: str | None
    turn_id: str | None
    credential_kind: str
    authority: CallerAuthority


class CallerNotResolved(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


_KEPT_CODES = frozenset({"wallet_system_agent"})


def _agent_pat(request: Request, user: Any, agent_id: str) -> WalletCaller:
    from app.agents_model import is_admin_manageable_system_agent
    from app.auth.pat_resolver import pat_is_expired
    from src.repositories import access_token_repo, agents_repo, users_repo
    from src.service_accounts import is_system_identity

    wallet_repo()
    payload = getattr(request.state, "token_payload", None) or {}
    record = access_token_repo().get_by_id(payload.get("jti") or "")
    if (
        not record
        or record.get("revoked_at") is not None
        or pat_is_expired(record)
        or record.get("agent_id") != agent_id
    ):
        raise CallerNotResolved("wallet_requires_agent")
    agent = agents_repo().get_by_id(agent_id)
    if not agent or agent.get("deleted_at") is not None:
        raise CallerNotResolved("wallet_requires_agent")
    owner = users_repo().get_by_id(agent.get("owner_user_id") or "")
    if is_admin_manageable_system_agent(agent) or is_system_identity(owner):
        raise CallerNotResolved("wallet_system_agent")
    if not owner or not bool(owner.get("active", True)):
        raise CallerNotResolved("wallet_requires_agent")
    return WalletCaller(
        user_id=user["id"],
        agent_id=agent_id,
        spender_user_id=owner["id"],
        human=False,
        session_id=None,
        turn_id=None,
        credential_kind="agent_pat",
        authority=agent_call_authority(user, agent_id),
    )


def _mcp_bridge_session_id(request: Request) -> str | None:
    payload = getattr(request.state, "token_payload", None) or {}
    if payload.get("typ") != "session" or payload.get("scope") != "mcp-oauth":
        return None
    session_id = payload.get("chat_session_id")
    return session_id if isinstance(session_id, str) and session_id else None


def _session_funding_user(session_id: str) -> str:
    wallet_repo()
    try:
        return funding_user_id_for_session(session_id)
    except UnknownSession:
        raise CallerNotResolved("wallet_requires_agent") from None


def _turn_id(session_id: str | None) -> str | None:
    if not session_id:
        return None
    from app.chat.turn_context import read_turn, started_no_later_than

    turn = read_turn(session_id)
    if turn is None or not started_no_later_than(turn, datetime.now(UTC)):
        return None
    return turn.turn_id


def _mcp_bridge(session_id: str, user: dict) -> WalletCaller:
    from app.api.mcp_policy import AgentIdentityUnavailable, credential_agent_id

    session = chat_session_repo().get_session(session_id)
    if session is None or str(session.user_email).lower() != str(user.get("email") or "").lower():
        raise CallerNotResolved("wallet_requires_agent")
    try:
        agent_id = credential_agent_id(user, chat_session_id=session_id)
    except AgentIdentityUnavailable:
        raise CallerNotResolved("wallet_requires_agent") from None
    if not agent_id:
        raise CallerNotResolved("wallet_requires_agent")
    return WalletCaller(
        user_id=user["id"],
        agent_id=agent_id,
        spender_user_id=_session_funding_user(session_id),
        human=False,
        session_id=session_id,
        turn_id=_turn_id(session_id),
        credential_kind="mcp_bridge",
        authority=agent_call_authority(user, agent_id),
    )


def _bound_session(request: Request, user: Any) -> tuple[str, str, str]:
    if isinstance(user, AgentPrincipal):
        if not user.caller_user_id or not user.caller_email:
            raise HTTPException(status_code=403, detail={"code": "agent_session_requires_resolved_caller"})
        return user.session_id, user.caller_user_id, user.caller_email
    if isinstance(user, ChannelAnswerPrincipal):
        raise HTTPException(status_code=403, detail={"code": "requires_agent_session"})
    session_id = getattr(request.state, "chat_session_id", None)
    if not session_id:
        raise HTTPException(status_code=403, detail={"code": "requires_agent_session"})
    return session_id, user["id"], user["email"]


def _agent_session(request: Request, user: Any) -> WalletCaller:
    try:
        session_id, caller_user_id, _email = _bound_session(request, user)
    except HTTPException:
        raise CallerNotResolved("wallet_requires_agent") from None
    session = chat_session_repo().get_session(session_id)
    if session is None:
        raise CallerNotResolved("wallet_requires_agent")
    agent_id = user.agent_id if isinstance(user, AgentPrincipal) else getattr(session, "agent_id", None)
    if not agent_id:
        raise CallerNotResolved("wallet_requires_agent")
    spender_user_id = _session_funding_user(session_id)
    if spender_user_id != caller_user_id:
        raise CallerNotResolved("wallet_requires_agent")
    return WalletCaller(
        user_id=caller_user_id,
        agent_id=agent_id,
        spender_user_id=spender_user_id,
        human=False,
        session_id=session_id,
        turn_id=_turn_id(session_id),
        credential_kind="agent_session",
        authority=agent_call_authority(user, agent_id),
    )


def _is_human(request: Request, user: dict) -> bool:
    from app.auth.dependencies import require_human_credential

    try:
        require_human_credential(request, user)
    except HTTPException:
        return False
    return True


def _person(request: Request, user: dict) -> WalletCaller:
    payload = getattr(request.state, "token_payload", None) or {}
    return WalletCaller(
        user_id=user["id"],
        agent_id=None,
        spender_user_id=user["id"],
        human=_is_human(request, user),
        session_id=None,
        turn_id=None,
        credential_kind="person_pat" if payload.get("typ") == "pat" else "person_session",
        authority=agent_call_authority(user, None),
    )


def _carries_chat_session(request: Request, user: Any) -> bool:
    if isinstance(user, PRINCIPAL_TYPES):
        return True
    state = getattr(request, "state", None)
    payload = getattr(state, "token_payload", None) or {}
    return bool(
        getattr(state, "chat_session_id", None) or payload.get("chat_session_id") or payload.get("scope") == "chat"
    )


def _data_app_credential(request: Request, user: Any) -> bool:
    if isinstance(user, DataAppViewerPrincipal):
        return True
    payload = getattr(getattr(request, "state", None), "token_payload", None) or {}
    scope = payload.get("scope")
    return isinstance(scope, str) and scope.startswith("data-app")


def resolve(request: Request, user: Any) -> WalletCaller:
    if _data_app_credential(request, user):
        raise CallerNotResolved("wallet_requires_agent")
    pat_agent_id = agent_id_from_request(request)
    if pat_agent_id:
        return _agent_pat(request, user, pat_agent_id)
    bridge_session_id = _mcp_bridge_session_id(request)
    if bridge_session_id is not None and isinstance(user, dict):
        return _mcp_bridge(bridge_session_id, user)
    if _carries_chat_session(request, user):
        return _agent_session(request, user)
    if not isinstance(user, dict) or not user.get("id"):
        raise CallerNotResolved("wallet_requires_agent")
    return _person(request, user)


def resolve_wallet_caller(request: Request, user=Depends(get_current_user)) -> WalletCaller:
    try:
        return resolve(request, user)
    except CallerNotResolved as exc:
        code = exc.code if exc.code in _KEPT_CODES else Refusal.caller_unresolved.value
        raise HTTPException(status_code=403, detail={"code": code}) from None
