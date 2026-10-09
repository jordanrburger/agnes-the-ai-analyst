from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal


class UnknownSession(LookupError):
    pass


def funding_user_for_session(session_id: str) -> dict:
    from src.repositories import chat_session_repo, users_repo

    session = chat_session_repo().get_session(session_id)
    if session is None:
        raise UnknownSession(f"chat session {session_id} does not exist")
    user = users_repo().get_by_email_ci(session.user_email)
    if user is None or not bool(user.get("active", True)):
        raise UnknownSession(f"chat session {session_id} belongs to no active user")
    return user


def funding_user_id_for_session(session_id: str) -> str:
    return funding_user_for_session(session_id)["id"]


@dataclass(frozen=True)
class FundingDecision:
    source: Literal["own", "shared", "none"]
    mandate: dict[str, Any] | None = None
    payer_user_id: str | None = None
    switched_from: dict[str, Any] | None = None

    @property
    def shared(self) -> bool:
        return self.source == "shared"


NO_FUNDING = FundingDecision("none")


def _lapsed_summary(mandate: dict[str, Any]) -> dict[str, Any]:
    status = "expired" if mandate["status"] == "active" else mandate["status"]
    return {"mandate_id": mandate["id"], "status": status}


def resolve_funding(
    repo: Any, agent_id: str, session_id: str | None, caller_user_id: str, now: datetime
) -> FundingDecision:
    own = repo.find_active_mandate(agent_id, session_id, caller_user_id, now)
    if own is not None:
        return FundingDecision("own", own, caller_user_id)
    owner_id = repo.agent_owner_id(agent_id)
    if owner_id is None or owner_id == caller_user_id:
        return NO_FUNDING
    shared = repo.owner_shared_mandate_for(agent_id, owner_id, caller_user_id, now)
    if shared is None:
        return NO_FUNDING
    from src.wallet.runnable import can_run_agent

    if not can_run_agent(caller_user_id, agent_id):
        return NO_FUNDING
    lapsed = repo.latest_lapsed_mandate(agent_id, session_id, caller_user_id, now)
    return FundingDecision(
        "shared",
        shared,
        shared["funding_user_id"],
        _lapsed_summary(lapsed) if lapsed is not None else None,
    )
