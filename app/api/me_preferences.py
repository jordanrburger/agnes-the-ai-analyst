from __future__ import annotations

from typing import Literal

import duckdb
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app import switches
from app.auth.access import require_admin
from app.auth.agent_surface_parity import (
    require_human_credential_to_raise,
    require_person_credential_to_read_own,
)
from app.auth.dependencies import _get_db, require_session_or_user_pat, require_session_token
from app.auth.human_witnessed import deny_non_human
from src.audit_helpers import log_safe
from src.repositories import user_preferences_repo

router = APIRouter(prefix="/api/me/preferences", tags=["me-preferences"])

current_user = require_session_or_user_pat()


class PreferredLanguage(BaseModel):
    """The caller's preferred language: `cs`, `en`, or null when not set."""

    language: Literal["cs", "en"] | None = None


@router.get("/language", response_model=PreferredLanguage)
def get_preferred_language(user: dict = Depends(current_user)) -> PreferredLanguage:
    """The caller's preferred language. It sets the language of the phone-number verification call and of voice calls with agents."""
    return PreferredLanguage(language=user_preferences_repo().get_language(str(user["id"])))


@router.put("/language", response_model=PreferredLanguage)
def set_preferred_language(body: PreferredLanguage, user: dict = Depends(current_user)) -> PreferredLanguage:
    """Set or clear the caller's preferred language. Null clears it, so calls fall back to the browser language or the phone number's country."""
    language = user_preferences_repo().set_language(str(user["id"]), body.language)
    log_safe(
        user_id=user["id"],
        action="user.language.update",
        resource=f"user:{user['id']}",
        params={"language": language},
    )
    return PreferredLanguage(language=language)


class ArtifactCommentEmails(BaseModel):
    """Which artifact comments email the caller: `all` (mentions and replies in threads they started or replied in), `mentions` or `none`."""

    artifact_comment_emails: Literal["all", "mentions", "none"]


def _require_artifact_comment_emails() -> None:
    if not switches.switch_value("artifact_comment_emails"):
        raise HTTPException(
            status_code=409,
            detail={
                "error": "artifact_comment_emails_disabled",
                "message": "artifact comment emails are switched off on this instance",
            },
        )


@router.get("/artifact-comment-emails", response_model=ArtifactCommentEmails)
def get_artifact_comment_emails(user: dict = Depends(current_user)) -> ArtifactCommentEmails:
    """Which artifact comments email the caller. `all` until they choose otherwise."""
    _require_artifact_comment_emails()
    return ArtifactCommentEmails(
        artifact_comment_emails=user_preferences_repo().get_artifact_comment_emails(str(user["id"]))
    )


@router.put("/artifact-comment-emails", response_model=ArtifactCommentEmails)
def set_artifact_comment_emails(
    body: ArtifactCommentEmails, user: dict = Depends(current_user)
) -> ArtifactCommentEmails:
    """Choose which artifact comments email the caller: `all`, `mentions` or `none`. `none` also stops mention emails; Agnes notifications are unchanged."""
    _require_artifact_comment_emails()
    value = user_preferences_repo().set_artifact_comment_emails(str(user["id"]), body.artifact_comment_emails)
    log_safe(
        user_id=user["id"],
        action="user.artifact_comment_emails.update",
        resource=f"user:{user['id']}",
        params={"artifact_comment_emails": value},
    )
    return ArtifactCommentEmails(artifact_comment_emails=value)


class GoogleChatNotifications(BaseModel):
    """Whether Agnes may send the caller direct messages in Google Chat. `true` until they turn it off."""

    google_chat_notifications: bool


def _require_google_chat() -> None:
    if not switches.switch_value("google_chat_notifications"):
        raise HTTPException(status_code=404, detail={"kind": "google_chat_disabled"})


@router.get("/google-chat-notifications", response_model=GoogleChatNotifications)
def get_google_chat_notifications(user: dict = Depends(current_user)) -> GoogleChatNotifications:
    """Whether Agnes may send the caller direct messages in Google Chat. On until they turn it off."""
    _require_google_chat()
    return GoogleChatNotifications(
        google_chat_notifications=user_preferences_repo().get_google_chat_notifications(str(user["id"]))
    )


@router.put("/google-chat-notifications", response_model=GoogleChatNotifications)
def set_google_chat_notifications(
    body: GoogleChatNotifications, user: dict = Depends(current_user)
) -> GoogleChatNotifications:
    """Turn Google Chat direct messages from Agnes on or off for the caller. Agnes notifications, email, Slack and Telegram are unchanged."""
    _require_google_chat()
    value = user_preferences_repo().set_google_chat_notifications(str(user["id"]), body.google_chat_notifications)
    log_safe(
        user_id=user["id"],
        action="user.google_chat_notifications.update",
        resource=f"user:{user['id']}",
        params={"google_chat_notifications": value},
    )
    return GoogleChatNotifications(google_chat_notifications=value)


class QuestionOffers(BaseModel):
    """Whether Agnes may offer the caller open knowledge questions colleagues raised, under a finished chat answer. `true` until they turn it off."""

    question_offers: bool


def _require_question_offers() -> None:
    if not (switches.switch_value("corporate_memory_v2") and switches.switch_value("memory_question_offers")):
        raise HTTPException(status_code=404, detail={"error": "question_offers_disabled"})


@router.get("/question-offers", response_model=QuestionOffers)
def get_question_offers(user: dict = Depends(current_user)) -> QuestionOffers:
    """Whether Agnes may offer the caller open knowledge questions in chat. On until they turn it off."""
    _require_question_offers()
    return QuestionOffers(question_offers=user_preferences_repo().get_question_offers(str(user["id"])))


@router.put("/question-offers", response_model=QuestionOffers)
def set_question_offers(body: QuestionOffers, user: dict = Depends(current_user)) -> QuestionOffers:
    """Turn offers of open knowledge questions in chat on or off for the caller. Offers already shown stay answerable."""
    _require_question_offers()
    value = user_preferences_repo().set_question_offers(str(user["id"]), body.question_offers)
    log_safe(
        user_id=user["id"],
        action="user.question_offers.update",
        resource=f"user:{user['id']}",
        params={"question_offers": value},
    )
    return QuestionOffers(question_offers=value)


ApprovalLevelValue = Literal["ask", "except_critical", "everything"]


class ApprovalLevel(BaseModel):
    """How much your agents may do without asking: `ask` (every action asks), `except_critical` (everything you ask for in a chat runs at once; critical actions still ask) or `everything` (also what agents do on their own and in unattended runs). Deleting an agent, sharing with everyone and plans always ask; spending over a wallet budget is refused by the wallet."""

    level: ApprovalLevelValue


class ApprovalLevelOut(ApprovalLevel):
    """Your default approval level. `limit` is the highest level the instance admin allows; `effective` is what applies, your level held to that limit."""

    limit: ApprovalLevelValue
    effective: ApprovalLevelValue


class AgentApprovalLevel(BaseModel):
    """Your approval level for one agent: `level` is your override (null uses your default), `effective` is what applies, held to `limit`, the highest level the instance admin allows."""

    agent_id: str
    level: ApprovalLevelValue | None = None
    effective: ApprovalLevelValue
    limit: ApprovalLevelValue


class AgentApprovalLevelUpdate(BaseModel):
    """Set or clear your approval level for one agent; null goes back to your default."""

    level: ApprovalLevelValue | None = None


def _require_approval_levels() -> None:
    if not switches.switch_value("approval_levels"):
        raise HTTPException(
            status_code=404,
            detail={
                "error": "approval_levels_disabled",
                "message": "approval levels are switched off on this instance",
            },
        )


def _usable_agent(agent_id: str, user: dict, conn: duckdb.DuckDBPyConnection) -> dict:
    from app.api.agents_admin import _load_agent

    return _load_agent(agent_id, user, conn, require_owner=False)


def _require_within_limit(level: str | None) -> None:
    from app.chat.approval_level import instance_limit, within_limit

    if level is not None and not within_limit(level):
        raise HTTPException(
            status_code=400,
            detail={
                "error": "approval_level_above_instance_limit",
                "message": f"your admin allows at most {instance_limit()} on this instance",
                "limit": instance_limit(),
            },
        )


def _default_level(user_id: str) -> ApprovalLevelOut:
    from app.chat.approval_level import capped, instance_limit

    level = user_preferences_repo().get_approval_level(user_id)
    return ApprovalLevelOut(level=level, limit=instance_limit(), effective=capped(level))


def _require_session_to_raise(request: Request, user: dict, before: str, after: str) -> None:
    from app.chat.approval_level import raises

    if raises(before, after):
        require_session_token(request, user)


def _agent_level(user_id: str, agent_id: str) -> AgentApprovalLevel:
    from app.chat.approval_level import capped, instance_limit

    repo = user_preferences_repo()
    return AgentApprovalLevel(
        agent_id=agent_id,
        level=repo.get_agent_approval_level(user_id, agent_id),
        effective=capped(repo.effective_approval_level(user_id, agent_id)),
        limit=instance_limit(),
    )


@router.get("/approval-level", response_model=ApprovalLevelOut)
def get_approval_level(user: dict = Depends(require_person_credential_to_read_own)) -> ApprovalLevelOut:
    """Your default approval level for every agent you use. `ask` until you choose otherwise. `limit` is the highest level the instance admin allows (`features.approval_level_limit`) and `effective` your level held to it. With `agent_surface_parity` on, also readable with the CLI login token and your Claude connector; never from an agent run."""
    _require_approval_levels()
    return _default_level(str(user["id"]))


@router.put("/approval-level", response_model=ApprovalLevelOut)
def set_approval_level(
    body: ApprovalLevel, request: Request, user: dict = Depends(require_human_credential_to_raise)
) -> ApprovalLevelOut:
    """Choose your default approval level. Only you, signed in, can change it: never an agent or a token. A level above the instance limit is refused (`400 approval_level_above_instance_limit`). With `agent_surface_parity` on, also with your own full-surface personal token (`agnes agent approval-level set`); never with the CLI login token, a Claude connector or an agent run."""
    _require_approval_levels()
    deny_non_human(user, request, what="Your approval level")
    _require_within_limit(body.level)
    _require_session_to_raise(request, user, user_preferences_repo().get_approval_level(str(user["id"])), body.level)
    level = user_preferences_repo().set_approval_level(str(user["id"]), body.level)
    log_safe(
        user_id=user["id"],
        action="user.approval_level.update",
        resource=f"user:{user['id']}",
        params={"level": level},
    )
    return _default_level(str(user["id"]))


@router.get("/approval-level/agents/{agent_id}", response_model=AgentApprovalLevel)
def get_agent_approval_level(
    agent_id: str,
    user: dict = Depends(require_person_credential_to_read_own),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> AgentApprovalLevel:
    """Your approval level for one agent you own or that is shared with you. With `agent_surface_parity` on, also readable with the CLI login token and your Claude connector."""
    _require_approval_levels()
    _usable_agent(agent_id, user, conn)
    return _agent_level(str(user["id"]), agent_id)


@router.put("/approval-level/agents/{agent_id}", response_model=AgentApprovalLevel)
def set_agent_approval_level(
    agent_id: str,
    body: AgentApprovalLevelUpdate,
    request: Request,
    user: dict = Depends(require_human_credential_to_raise),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> AgentApprovalLevel:
    """Set your approval level for one agent, or null to use your default. It applies to you only, also on an agent shared with you. A level above the instance limit is refused (`400 approval_level_above_instance_limit`). With `agent_surface_parity` on, also with your own full-surface personal token; never with the CLI login token, a Claude connector or an agent run."""
    _require_approval_levels()
    deny_non_human(user, request, what="Your approval level")
    _usable_agent(agent_id, user, conn)
    _require_within_limit(body.level)
    repo = user_preferences_repo()
    after = body.level if body.level is not None else repo.get_approval_level(str(user["id"]))
    _require_session_to_raise(request, user, repo.effective_approval_level(str(user["id"]), agent_id), after)
    level = repo.set_agent_approval_level(str(user["id"]), agent_id, body.level)
    log_safe(
        user_id=user["id"],
        action="user.approval_level.agent_update",
        resource=f"agent:{agent_id}",
        params={"agent_id": agent_id, "level": level},
    )
    return _agent_level(str(user["id"]), agent_id)


class AgentAdminTools(BaseModel):
    """Whether admin tools are on in the calling admin's own conversations with one of their agents."""

    agent_id: str
    enabled: bool = Field(description="Admin tools are on in your conversations with this agent.")
    available: bool = Field(description="The agent can have admin tools: you own it and it is not narrowed.")
    reason: str | None = Field(default=None, description="Why the agent cannot have admin tools, when it cannot.")


class AgentAdminToolsUpdate(BaseModel):
    enabled: bool


def _own_agent_for_admin_tools(agent_id: str, user: dict, conn: duckdb.DuckDBPyConnection) -> dict:
    from src import agent_admin_tools

    agent = _usable_agent(agent_id, user, conn)
    if agent_admin_tools.availability(agent, str(user["id"])) == "not_owner":
        raise HTTPException(
            status_code=404,
            detail={"error": "admin_tools_not_your_agent", "message": agent_admin_tools.UNAVAILABLE_REASON["not_owner"]},
        )
    return agent


def _admin_tools_out(agent: dict, user_id: str) -> AgentAdminTools:
    from src import agent_admin_tools

    availability = agent_admin_tools.availability(agent, user_id)
    if availability != "available":
        return AgentAdminTools(
            agent_id=agent["id"], enabled=False, available=False, reason=agent_admin_tools.UNAVAILABLE_REASON[availability]
        )
    return AgentAdminTools(agent_id=agent["id"], enabled=agent_admin_tools.chosen(user_id, agent), available=True)


@router.get("/admin-tools/agents/{agent_id}", response_model=AgentAdminTools)
def get_agent_admin_tools(
    agent_id: str,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> AgentAdminTools:
    """Admins only: whether admin tools are on in your own conversations with one of your agents. A narrowed agent (selected data, connections, memory or plugins) can never have them (`available: false` with the reason). Your default agent starts with them on, every other agent off. `404 admin_tools_not_your_agent` for an agent you do not own."""
    return _admin_tools_out(_own_agent_for_admin_tools(agent_id, user, conn), str(user["id"]))


@router.put(
    "/admin-tools/agents/{agent_id}",
    response_model=AgentAdminTools,
    dependencies=[Depends(require_session_token)],
)
def set_agent_admin_tools(
    agent_id: str,
    body: AgentAdminToolsUpdate,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> AgentAdminTools:
    """Admins only: turn admin tools on or off in your own conversations with one of your agents. Nobody else who talks to the agent is affected. Browser session only: a chat, agent or personal token is refused, so an agent can never give itself admin tools. `400 admin_tools_unavailable` for a narrowed agent, `404 admin_tools_not_your_agent` for an agent you do not own, `501` on a DuckDB-backed instance. An open conversation gets the change with its next message."""
    from src import agent_admin_tools
    from src.repositories import use_pg

    if not use_pg():
        raise HTTPException(
            status_code=501,
            detail={"error": "admin_tools_unavailable", "message": "Admin tools for agents need a Postgres-backed instance"},
        )
    agent = _own_agent_for_admin_tools(agent_id, user, conn)
    availability = agent_admin_tools.availability(agent, str(user["id"]))
    if availability != "available":
        raise HTTPException(
            status_code=400,
            detail={"error": "admin_tools_unavailable", "message": agent_admin_tools.UNAVAILABLE_REASON[availability]},
        )
    enabled = user_preferences_repo().set_agent_admin_tools(str(user["id"]), agent["id"], body.enabled)
    log_safe(
        user_id=user["id"],
        action="agent.admin_tools.update",
        resource=f"agent:{agent['id']}",
        params={"agent_id": agent["id"], "enabled": enabled},
    )
    return _admin_tools_out(agent, str(user["id"]))
