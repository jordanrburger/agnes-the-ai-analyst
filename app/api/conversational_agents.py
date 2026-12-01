from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any
from urllib.parse import quote
from uuid import NAMESPACE_URL, uuid5

import duckdb
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.api.agent_topics import require_posting_session
from app.api.agents_admin import (
    CreateAgentRequest,
    _own_computer,
    agent_delete_fence,
    create_agent_profile,
    delete_agent_profile,
    refuse_undeletable,
)
from app.api.agents_builder_shared import (
    _canonical_plugin_id,
    _classify_knowledge,
    scope_item_refused,
)
from app.api.mcp_passthrough import _visible_passthrough_tools
from app.api.mcp_policy import CallerAuthority, agent_principal_authority, caller_authority
from app.auth.access import require_agent_profiles_enabled
from app.auth.dependencies import _get_db, get_current_user, require_human_credential, require_session_token
from app.auth.session_principal import AgentPrincipal
from app.chat.agent_conversations import new_thread_session_id, require_conversations_enabled
from src.agent_chat_setup.check_before import CHECK_BEFORE, with_check_before
from src.agent_instruction_history import RevisionMeta
from src.agent_chat_setup.names import generated_agent_name
from src.agent_chat_setup.opening import seed_opening
from src.agent_chat_setup.switch import require_enabled
from src.agent_scope_intersection import identity_ids_for_type, resolve_caller_authority
from src.human_turn import HUMAN_CHAT_SURFACES, HumanTurnRefused, verified_human_turn
from src.repositories import (
    agent_action_policy_repo,
    agent_conversation_repo,
    agent_runs_repo,
    agents_repo,
    chat_channel_repo,
    chat_session_repo,
    idempotency_repo,
    mcp_sources_repo,
    tool_registry_repo,
    use_pg,
    users_repo,
)

router = APIRouter(
    prefix="/api/v1/conversational-agents",
    tags=["agents"],
    dependencies=[
        Depends(require_agent_profiles_enabled),
        Depends(require_enabled),
        Depends(require_conversations_enabled),
    ],
)

REPLAY_TTL = 86400
OPERATION_LEASE_S = 120


class ConversationalAgentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = Field(min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9_-]+$")
    name: str | None = Field(default=None, max_length=120)
    instructions: str | None = Field(default=None, max_length=20000)
    description: str | None = Field(default=None, max_length=1000)
    role: str | None = Field(default=None, max_length=1000)
    tone: str | None = Field(default=None, max_length=200)
    greeting: str | None = Field(default=None, max_length=1000)
    check_before: str | None = Field(default=None, max_length=32)
    knowledge: list[str] = Field(default_factory=list, max_length=100)
    plugins: list[str] = Field(default_factory=list, max_length=100)
    connections: list[str] = Field(default_factory=list, max_length=100)
    template_entity_id: str | None = None

    @field_validator("name", "instructions", "greeting", "check_before")
    @classmethod
    def blank_is_unset(cls, value: str | None) -> str | None:
        stripped = (value or "").strip()
        return stripped or None


class ConversationalAgentOut(BaseModel):
    agent_id: str
    slug: str
    name: str
    conversation_id: str
    url: str
    web_url: str | None = None
    created: bool


class ConversationalAgentUndoOut(BaseModel):
    agent_id: str
    undone: bool


def _err(code: str, status: int = 409) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code})


def _human_owner(principal: tuple[str, str, str]) -> tuple[dict[str, Any], dict[str, str]]:
    session_id, user_id, email = principal
    user = users_repo().get_by_id(user_id)
    session = chat_session_repo().get_session(session_id)
    agent_id = str(getattr(session, "agent_id", None) or "")
    agent = agents_repo().get_by_id(agent_id) if agent_id else None
    if (
        user is None
        or user.get("active") is False
        or str(user.get("email") or "").lower() != email.lower()
        or agent is None
        or agent.get("deleted_at") is not None
        or str(agent.get("owner_user_id")) != user_id
    ):
        raise _err("not_your_agent", 403)
    try:
        witness = verified_human_turn(user, session_id, agent_id, HUMAN_CHAT_SURFACES)
    except HumanTurnRefused as exc:
        raise _err(exc.code, 403) from exc
    return user, witness


def _require_known_check_before(body: ConversationalAgentRequest) -> None:
    if body.check_before is not None and body.check_before not in CHECK_BEFORE:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "invalid_check_before",
                "message": f"check_before is one of: {', '.join(CHECK_BEFORE)}.",
            },
        )


def _with_requested_check(agent: dict[str, Any], check_before: str | None, owner_id: str) -> dict[str, Any]:
    if check_before is None:
        return agent
    current = str(agent.get("system_prompt") or "")
    wanted = with_check_before(current, check_before)
    if wanted == current:
        return agent
    agents_repo().update(agent["id"], revision=RevisionMeta(by=owner_id), system_prompt=wanted)
    return agents_repo().get_by_id(agent["id"]) or agent


def _require_name_for_stated_purpose(body: ConversationalAgentRequest) -> None:
    stated_purpose = any((value or "").strip() for value in (body.instructions, body.description, body.role))
    if body.name is None and stated_purpose and not body.template_entity_id:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "name_from_purpose_required",
                "message": "The person said what the agent is for: name it from that purpose, "
                "in two or three words such as 'Invoice Summariser', and call again with the same key.",
            },
        )


def _validate_scope(
    user_id: str,
    source_agent_id: str,
    authenticated: Any,
    knowledge: list[str],
    plugins: list[str],
    connections: list[str],
) -> None:
    source_reach = resolve_caller_authority(source_agent_id, user_id)
    if isinstance(authenticated, AgentPrincipal):
        if authenticated.agent_id != source_agent_id or authenticated.caller_user_id != user_id:
            raise _err("not_your_agent", 403)
        source_reach = {
            resource_type: ids & authenticated.intersection.get(resource_type, frozenset())
            for resource_type, ids in source_reach.items()
        }
        source_authority = caller_authority(authenticated)
    else:
        source_authority = agent_principal_authority(source_agent_id, user_id, user_id)
    classified = _classify_knowledge(knowledge)
    known = {item_id for _, item_id in classified}
    for item_id in knowledge:
        if item_id not in known:
            raise scope_item_refused("knowledge", item_id)
    for item_type, item_id in classified:
        if item_id not in (identity_ids_for_type(user_id, item_type) & source_reach.get(item_type, frozenset())):
            raise scope_item_refused(item_type, item_id)
    allowed_plugins = identity_ids_for_type(user_id, "marketplace_plugin") & source_reach.get(
        "marketplace_plugin", frozenset()
    )
    for raw in plugins:
        if _canonical_plugin_id(raw) not in allowed_plugins:
            raise scope_item_refused("plugin", raw)
    if connections:
        from src.agent_scope_intersection import writer_can_access_item
        from src.wallet.access_classify import is_purchased_source

        allowed_connections = {
            str(tool["source_id"])
            for tool in _visible_passthrough_tools(CallerAuthority(user_id=user_id, is_admin=False))
        }
        source_connections = {str(tool["source_id"]) for tool in _visible_passthrough_tools(source_authority)}
        for source_id in connections:
            source = mcp_sources_repo().get(source_id)
            purchased = is_purchased_source(source_id)
            if (
                source is None
                or not source.get("enabled", True)
                or source_id not in source_connections
                or (purchased and not writer_can_access_item(user_id, "connection", source_id))
                or (not purchased and source_id not in allowed_connections)
            ):
                raise scope_item_refused("connection", source_id)


def _web_url(path: str) -> str | None:
    from app.auth.public_url import shareable_origin

    origin = shareable_origin()
    return f"{origin}{path}" if origin else None


def _inherited_policy(source_agent_id: str, connections: list[str]) -> dict[str, Any]:
    if not connections or not use_pg():
        return {}
    policy = agent_action_policy_repo().policy_for_agent(source_agent_id)
    if not policy:
        return {}
    source_of = {tool_id: str((tool_registry_repo().get(tool_id) or {}).get("source_id")) for tool_id in policy}
    projected = {tool_id: rules for tool_id, rules in policy.items() if source_of[tool_id] in connections}
    for connection in connections:
        if connection not in {source_of[tool_id] for tool_id in projected}:
            raise scope_item_refused("connection", connection)
    return projected


@contextmanager
def _released_on_failure(replay: Any, key: str, owner_id: str, agent_id: str, lease: dict[str, Any]) -> Iterator[None]:
    try:
        yield
    except BaseException:
        replay.release_operation(key, owner_id, agent_id, lease["claim"])
        raise


def _hold_lease(
    replay: Any, key: str, owner_id: str, agent_id: str, lease: dict[str, Any], progress: str | None = None
) -> None:
    claim = replay.renew_operation(key, owner_id, agent_id, lease["claim"], OPERATION_LEASE_S, progress)
    if claim is None:
        raise _err("creation_in_progress")
    lease["claim"] = claim


@router.post(
    "",
    status_code=201,
    response_model=ConversationalAgentOut,
    responses={
        200: {
            "model": ConversationalAgentOut,
            "description": "An earlier creation under the same key, replayed or resumed",
        }
    },
)
def create_from_conversation(
    body: ConversationalAgentRequest,
    response: Response,
    principal: tuple[str, str, str] = Depends(require_posting_session),
    authenticated: Any = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> dict[str, Any]:
    """Create a ready, selected-scope agent for the original human in their live chat (web, Slack or Teams).

    The server verifies the current human message and refuses unattended, delegated and shared sessions.
    `name` and `instructions` are optional. A request that states the agent's purpose (`instructions`,
    `description` or `role`) without a `name` answers `422 name_from_purpose_required`: the caller names
    the agent from that purpose. With neither, the agent gets a generated name, the same on retry.
    `key` identifies this creation within that human message; an identical retry returns the same agent
    and main conversation. Changed terms under the same key return `409 idempotency_conflict`.
    Requested resources must be available to both the human and the current agent session.
    `greeting` is the sentence the new agent opens its conversation with. With `agent_opens_ready` on, the
    conversation opens with the greeting alone (a default one when it is empty). Off, when `instructions`
    already say what to check before acting (their last line), it opens with the greeting alone and asks
    no setup questions; when only that check is open, the greeting leads the one question.
    `check_before` (`writes`, `outside`, `deletes`, `every_step`) sets that check: it replaces any check
    line in `instructions`; any other value answers `422 invalid_check_before`.
    No owner, scope modes, model policy, credentials, approvals or unattended permissions are accepted.
    """
    _require_known_check_before(body)
    owner, witness = _human_owner(principal)
    owner_id = str(owner["id"])
    _validate_scope(owner_id, witness["agent_id"], authenticated, body.knowledge, body.plugins, body.connections)
    operation = hashlib.sha256(
        json.dumps([principal[0], witness["source_message_id"], body.key], separators=(",", ":")).encode()
    ).hexdigest()
    key = f"conversational-agent:{operation}"
    request_hash = hashlib.sha256(body.model_dump_json(exclude_unset=True).encode()).hexdigest()
    replay = idempotency_repo()
    owner, current_witness = _human_owner(principal)
    if current_witness != witness:
        raise _err("human_turn_required", 403)
    slug = f"chat-{operation[:20]}"
    try:
        conversation_id = new_thread_session_id()
    except RuntimeError as exc:
        raise _err("chat_disabled") from exc
    operation_agent_id = str(uuid5(NAMESPACE_URL, json.dumps([key, owner_id, witness["agent_id"]])))
    progress = {"phase": "creating", "agent_id": operation_agent_id, "conversation_id": conversation_id}
    legacy_agent = agents_repo().get_by_slug(owner_id, slug, include_deleted=True)
    recovery = {
        **progress,
        "phase": "legacy_conflict" if legacy_agent is not None else "creating",
        "agent_id": legacy_agent["id"] if legacy_agent is not None else operation_agent_id,
    }
    if replay.get(key, owner_id, witness["agent_id"]) is None:
        _require_name_for_stated_purpose(body)
    saved = replay.reserve_operation(
        key,
        owner_id,
        witness["agent_id"],
        request_hash,
        json.dumps(progress),
        json.dumps(recovery),
        OPERATION_LEASE_S,
    )
    if saved["request_hash"] != request_hash:
        raise _err("idempotency_conflict")
    if not saved.get("response_body"):
        raise _err("creation_incomplete")
    completed = saved.get("status_code") in (200, 201)
    if not completed and not saved["claimed"]:
        raise _err("creation_in_progress")
    result = json.loads(saved["response_body"])
    if completed:
        agent = agents_repo().get_by_id(result["agent_id"])
        if agent is None or agent.get("deleted_at") is not None or agent.get("owner_user_id") != owner_id:
            raise _err("agent_no_longer_available")
        response.status_code = 200
        return {**result, "web_url": _web_url(result["url"]), "created": False}
    lease = {"claim": saved["claim"]}
    with _released_on_failure(replay, key, owner_id, witness["agent_id"], lease):
        operation_agent_id = result["agent_id"]
        conversation_id = result["conversation_id"]
        prior = agents_repo().get_by_id(operation_agent_id)
        if prior is not None and (
            prior.get("owner_user_id") != owner_id or prior.get("slug") != slug or prior.get("deleted_at") is not None
        ):
            raise _err("agent_no_longer_available")
        if result.get("phase") == "legacy_conflict":
            if prior is None:
                raise _err("agent_no_longer_available")
            raise HTTPException(status_code=409, detail={"code": "creation_requires_recovery", "agent_id": prior["id"]})
        if legacy_agent is not None and legacy_agent["id"] != operation_agent_id:
            if legacy_agent.get("deleted_at") is not None:
                raise _err("agent_no_longer_available")
            raise HTTPException(
                status_code=409, detail={"code": "creation_requires_recovery", "agent_id": legacy_agent["id"]}
            )
        if prior is not None and (prior.get("status") == "ready" or result.get("phase") == "profile_written"):
            created = prior
        else:
            source_policy = _inherited_policy(witness["agent_id"], body.connections)
            payload = CreateAgentRequest(
                **body.model_dump(exclude={"key", "name", "check_before"}, exclude_unset=True),
                name=body.name or generated_agent_name(operation),
                slug=slug,
                status="draft",
                graph_mode="none",
                action_policy=source_policy or None,
            )
            _hold_lease(replay, key, owner_id, witness["agent_id"], lease)
            created = create_agent_profile(
                payload,
                owner,
                conn,
                apply_template_presets=False,
                operation_agent_id=operation_agent_id,
                validate_scope=lambda knowledge, plugins, connections: _validate_scope(
                    owner_id, witness["agent_id"], authenticated, knowledge, plugins, connections
                ),
            )
        created = _with_requested_check(created, body.check_before, owner_id)
        _hold_lease(
            replay,
            key,
            owner_id,
            witness["agent_id"],
            lease,
            json.dumps({**result, "phase": "profile_written", "agent_id": created["id"]}),
        )
        conversation, _ = agent_conversation_repo().ensure_main(
            user_email=owner["email"], agent_id=created["id"], session_id=conversation_id
        )
        if prior is None or prior.get("status") != "ready":
            agents_repo().update(created["id"], status="ready")
        seed_opening(created, conversation.id)
        result = {
            "agent_id": created["id"],
            "slug": created["slug"],
            "name": created["name"],
            "conversation_id": conversation.id,
            "url": f"/chat?session={quote(conversation.id, safe='')}",
            "web_url": _web_url(f"/chat?session={quote(conversation.id, safe='')}"),
            "created": True,
        }
        _hold_lease(replay, key, owner_id, witness["agent_id"], lease)
        replay.fulfill(key, owner_id, witness["agent_id"], request_hash, json.dumps(result), 201, REPLAY_TTL)
        if prior is not None:
            response.status_code = 200
            result["created"] = False
        return result


def _undo_creation(
    agent_id: str, owner: dict[str, Any], audit_params: dict[str, Any], source_agent_id: str | None = None
) -> dict[str, Any]:
    agent = agents_repo().get_by_id(agent_id) if agent_id else None
    if agent is None or agent.get("deleted_at") is not None or str(agent.get("owner_user_id")) != str(owner["id"]):
        raise _err("agent_not_found", 404)
    record = idempotency_repo().creation_record(str(owner["id"]), agent_id)
    if record is None or (source_agent_id is not None and record["source_agent_id"] != source_agent_id):
        raise _err("creation_not_undoable")
    delete_unused_agent(agent_id, owner, {"undo_of": "agent.create", **audit_params})
    return {"agent_id": agent_id, "undone": True}


def agent_in_use(agent: dict[str, Any], owner: dict[str, Any]) -> bool:
    agent_id = str(agent["id"])
    return bool(
        chat_session_repo().agent_was_used(agent_id)
        or agent_runs_repo().list_for_agent(agent_id, limit=1)
        or chat_channel_repo().list_channels_for_agent(agent_id)
        or _own_computer(agent, owner) is not None
    )


def delete_unused_agent(
    agent_id: str,
    owner: dict[str, Any],
    audit_params: dict[str, Any],
    still_eligible: Callable[[dict[str, Any]], bool] | None = None,
) -> None:
    from app.api.agent_settings_changes import _agent_lock

    with agent_delete_fence(agent_id), _agent_lock(agent_id):
        agent = agents_repo().get_by_id(agent_id)
        if agent is None or agent.get("deleted_at") is not None:
            raise _err("agent_not_found", 404)
        if agent_in_use(agent, owner) or (still_eligible is not None and not still_eligible(agent)):
            raise _err("agent_in_use")
        refuse_undeletable(agent)
        agents_repo().soft_delete(agent_id)
    delete_agent_profile(agent, owner, audit_params, soft_deleted=True)


@router.post(
    "/{agent_id}/undo", response_model=ConversationalAgentUndoOut, dependencies=[Depends(require_session_token)]
)
def undo_agent_creation(agent_id: str, user: dict = Depends(require_human_credential)) -> dict[str, Any]:
    """Undo the creation of an agent made in chat, from the owner's browser, where the created-agent card offers it. The agent is deleted as `DELETE /api/v1/agents/{agent_id}` deletes it. It works for 24 hours after a creation made in chat by any of the owner's agents (`409 creation_not_undoable` otherwise), and only while nobody has written to the new agent in any conversation, it sits in no channel, it has no computer and it has not run (`409 agent_in_use`). Anyone but the owner gets `404 agent_not_found`."""
    owner = users_repo().get_by_id(str(user["id"]))
    if owner is None or owner.get("active") is False:
        raise _err("agent_not_found", 404)
    return _undo_creation(agent_id, owner, {"undone_via": "card"})


@router.post("/{agent_id}/undo-in-chat", response_model=ConversationalAgentUndoOut)
def undo_agent_creation_in_chat(
    agent_id: str,
    principal: tuple[str, str, str] = Depends(require_posting_session),
) -> dict[str, Any]:
    """Undo the creation of an agent from the owner's live chat, when the person takes it back in this turn: the agent is deleted as `DELETE /api/v1/agents/{agent_id}` deletes it. It works for 24 hours after the agent of this chat made it (`409 creation_not_undoable` for any other agent), and only while nobody has written to the new agent in any conversation, it sits in no channel, it has no computer and it has not run (`409 agent_in_use`). `403 not_your_agent` from a chat with an agent someone else owns; `403 human_turn_required` from a scheduled, triggered or delegated run; `404 agent_not_found` for an agent the person does not own."""
    owner, witness = _human_owner(principal)
    return _undo_creation(
        agent_id,
        owner,
        {"undone_via": "chat", "session_id": principal[0], "via_agent_id": witness["agent_id"]},
        source_agent_id=witness["agent_id"],
    )
