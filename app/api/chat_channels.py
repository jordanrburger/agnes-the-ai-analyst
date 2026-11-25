from __future__ import annotations

import asyncio
import logging
import threading
import time
from datetime import datetime
from typing import Any, Literal

import duckdb
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field, field_validator

from app.auth.access import can_access, require_admin, require_agent_profiles_enabled
from app.auth.dependencies import _get_db, get_current_user, require_person_credential
from app.auth.pat_resolver import agent_id_from_request
from app.chat import channel_turns
from app.chat.manager import get_current_chat_manager, is_blank_message
from app.cursor import check_limit
from app.resource_types import ResourceType
from src.agent_runnable import runnable_agent_ids
from src.audit_helpers import WindowedAuditGate, log_safe
from src.chat_channels import config as channel_config
from src.chat_channels import mentions as person_mentions
from src.chat_channels import rules
from src.chat_channels.capabilities import CHANNEL_ENGINE_PROVIDERS
from src.chat_channels.collaborative import member_note_subject
from src.repositories import agents_repo, chat_channel_repo, users_repo
from src.repositories import chat_channels_pg as pg
from src.request_memo import request_memo_scope

logger = logging.getLogger(__name__)

DISABLED_CODE = "chat_channels_disabled"

ADMISSION_STATUS = {
    "chat_channels_disabled": 404,
    "channel_shared_context_disabled": 404,
    "channel_not_found": 404,
    "not_a_member": 404,
    "mention_requires_agent_access": 403,
    "chat_access_denied": 403,
    "agent_not_allowed_in_channels": 403,
    "channel_archived": 409,
    "channel_sealed": 409,
    "channel_scope_not_shared": 409,
    "channel_agent_unavailable": 409,
    "concurrency_cap": 429,
}


MESSAGES_READ_AUDIT_WINDOW_SECONDS = 300
_MESSAGES_READ_GATE = WindowedAuditGate(window_s=MESSAGES_READ_AUDIT_WINDOW_SECONDS)
RAIL_PAUSED_TTL_SECONDS = 60
RAIL_PAUSED_CACHE_LIMIT = 5000


class _TtlCache:
    def __init__(self, ttl_seconds: float, limit: int) -> None:
        self._ttl = ttl_seconds
        self._limit = limit
        self._items: dict[Any, tuple[float, Any]] = {}
        self._lock = threading.Lock()

    def get(self, key: Any) -> tuple[bool, Any]:
        with self._lock:
            hit = self._items.get(key)
        if hit is not None and hit[0] > time.monotonic():
            return True, hit[1]
        return False, None

    def put(self, key: Any, value: Any) -> None:
        with self._lock:
            if len(self._items) >= self._limit:
                self._items.clear()
            self._items[key] = (time.monotonic() + self._ttl, value)


_rail_paused = _TtlCache(RAIL_PAUSED_TTL_SECONDS, RAIL_PAUSED_CACHE_LIMIT)
_readable_refusals = _TtlCache(RAIL_PAUSED_TTL_SECONDS, RAIL_PAUSED_CACHE_LIMIT)


def require_channels_enabled(user: Any = Depends(get_current_user)) -> None:
    if not channel_config.channels_enabled():
        raise HTTPException(status_code=404, detail={"code": DISABLED_CODE})


router = APIRouter(
    prefix="/api/v1",
    tags=["chat-channels"],
    dependencies=[
        Depends(request_memo_scope),
        Depends(require_channels_enabled),
        Depends(require_agent_profiles_enabled),
    ],
)
agent_router = APIRouter(
    prefix="/api/v1",
    tags=["chat-channels"],
    dependencies=[
        Depends(request_memo_scope),
        Depends(require_channels_enabled),
        Depends(require_agent_profiles_enabled),
    ],
)
admin_router = APIRouter(
    prefix="/api/admin",
    tags=["chat-channels"],
    dependencies=[Depends(require_admin), Depends(require_channels_enabled), Depends(require_person_credential)],
)


class ChatChannelScopeItemIn(BaseModel):
    type: Literal["data_package", "table", "collection"]
    id: str = Field(min_length=1, max_length=400)


class ChatChannelCopyFromIn(BaseModel):
    channel_id: str = Field(min_length=1, max_length=200)
    own_contributions: bool = False
    policy: bool = False
    members: bool = False
    consent: bool = False


class ChatChannelCreateBody(BaseModel):
    name: str = Field(min_length=1, max_length=400)
    description: str = Field(default="", max_length=channel_config.DESCRIPTION_MAX_CHARS)
    agent: str = Field(min_length=1, max_length=200)
    scope: list[ChatChannelScopeItemIn] = Field(default_factory=list, max_length=200)
    context_mode: Literal["floor", "contributed"] = "floor"
    copy_from: ChatChannelCopyFromIn | None = None

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        name = channel_config.normalize_name(value)
        if not name:
            raise ValueError("name must not be blank")
        return name


class ChatChannelUpdateBody(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=400)
    description: str | None = Field(default=None, max_length=channel_config.DESCRIPTION_MAX_CHARS)
    archived: bool | None = None

    @field_validator("name")
    @classmethod
    def _name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        name = channel_config.normalize_name(value)
        if not name:
            raise ValueError("name must not be blank")
        return name


class ChatChannelAddMemberBody(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    role: Literal["owner", "manager", "member"] = "member"


class ChatChannelMemberRoleBody(BaseModel):
    role: Literal["owner", "manager", "member"]


class ChatChannelCreateThreadBody(BaseModel):
    title: str = Field(min_length=1, max_length=400)

    @field_validator("title")
    @classmethod
    def _title(cls, value: str) -> str:
        title = channel_config.normalize_title(value)
        if not title:
            raise ValueError("title must not be blank")
        return title


class ChatChannelUpdateThreadBody(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=400)
    closed: bool | None = None

    @field_validator("title")
    @classmethod
    def _title(cls, value: str | None) -> str | None:
        if value is None:
            return None
        title = channel_config.normalize_title(value)
        if not title:
            raise ValueError("title must not be blank")
        return title


class ChatChannelPostMessageBody(BaseModel):
    text: str = Field(min_length=1)
    mention_agent: bool = False


class ChatChannelAllowAgentBody(BaseModel):
    allowed: bool


class ChatChannelProblemOut(BaseModel):
    user_id: str
    email: str | None = None
    reason: str
    items: list[str] = Field(default_factory=list)


class ChatChannelOut(BaseModel):
    id: str
    name: str
    description: str
    agent_id: str
    agent_slug: str | None = None
    agent_name: str | None = None
    created_by_user_id: str
    created_at: datetime
    archived_at: datetime | None = None
    role: str | None = None
    status: str | None = None
    member_count: int | None = None
    problems: list[ChatChannelProblemOut] | None = None
    sealed_items: list[str] | None = None
    viewer_user_id: str | None = None
    can_ask_agent: bool | None = None
    ask_agent_refusal: str | None = None
    context_mode: str = "floor"
    copied: dict[str, Any] | None = None
    kind: str | None = None
    main_thread_id: str | None = None
    artifact_id: str | None = None
    source_conversation_id: str | None = None


class ChatChannelListOut(BaseModel):
    source: Literal["server"] = "server"
    data: list[ChatChannelOut]


class ChatChannelMemberOut(BaseModel):
    user_id: str
    email: str | None = None
    name: str | None = None
    role: str
    joined_at: datetime


class ChatChannelMemberListOut(BaseModel):
    source: Literal["server"] = "server"
    data: list[ChatChannelMemberOut]


class ChatChannelScopeItemOut(BaseModel):
    resource_type: str
    resource_id: str
    declared_resource_type: str
    declared_resource_id: str
    policy_state: str


class ChatChannelScopeOut(BaseModel):
    source: Literal["server"] = "server"
    data: list[ChatChannelScopeItemOut]


class ChatChannelTurnOut(BaseModel):
    id: str
    thread_id: str
    channel_id: str
    kind: str
    status: str
    actor_user_id: str
    actor_name: str | None = None
    refusal_code: str | None = None
    created_at: datetime
    ended_at: datetime | None = None


class ChatChannelThreadOut(BaseModel):
    id: str
    channel_id: str
    title: str
    started_by_user_id: str
    message_count: int
    created_at: datetime
    last_message_at: datetime | None = None
    closed_at: datetime | None = None
    turn: ChatChannelTurnOut | None = None
    read_seq: int = 0
    unread: int = 0
    member_session_user_id: str | None = None


class ChatChannelThreadListOut(BaseModel):
    source: Literal["server"] = "server"
    data: list[ChatChannelThreadOut]


class ChatChannelUsedContributionOut(BaseModel):
    id: str
    kind: str
    title: str
    contributed_by_user_id: str
    contributed_by_name: str | None = None
    status: str


class ChatChannelToolCallOut(BaseModel):
    id: str
    tool: str
    contribution_id: str | None = None
    contribution_title: str | None = None
    contributed_by_user_id: str | None = None
    contributed_by_name: str | None = None
    arguments: dict[str, Any] = Field(default_factory=dict)
    result_summary: str | None = None
    status: str
    guard_rails: list[str] = Field(default_factory=list)
    blocked_by: str | None = None
    classifier_decision: str | None = None
    classifier_reason: str | None = None
    question_id: str | None = None
    created_at: datetime


class ChatChannelMessageOut(BaseModel):
    id: str
    thread_id: str
    seq: int
    author_kind: str
    author_user_id: str | None = None
    author_name: str | None = None
    agent_id: str | None = None
    agent_name: str | None = None
    body: str
    subject_name: str | None = None
    mentions_agent: bool
    turn_id: str | None = None
    created_at: datetime
    contributions_used: list[ChatChannelUsedContributionOut] | None = None
    tool_calls: list[ChatChannelToolCallOut] | None = None
    imported_from_conversation_id: str | None = None
    from_thread_id: str | None = None
    on_behalf_of_user_id: str | None = None
    reply_to_message_id: str | None = None


class ChatChannelMessageListOut(BaseModel):
    source: Literal["server"] = "server"
    data: list[ChatChannelMessageOut]
    has_more: bool
    next_after_seq: int | None = None
    last_seq: int = 0
    read_seq: int = 0
    thread_closed: bool = False
    turn: ChatChannelTurnOut | None = None


class ChatChannelTurnStateOut(BaseModel):
    id: str
    kind: str
    status: str
    actor_user_id: str


class ChatChannelThreadStateOut(BaseModel):
    source: Literal["server"] = "server"
    last_seq: int
    read_seq: int
    thread_closed: bool
    turn: ChatChannelTurnStateOut | None = None


class ChatChannelPostedMessageOut(BaseModel):
    message: ChatChannelMessageOut
    turn: ChatChannelTurnOut | None = None


class ChatChannelReadBody(BaseModel):
    seq: int = Field(ge=0)


class ChatChannelReadOut(BaseModel):
    thread_id: str
    read_seq: int
    last_seq: int
    unread: int


class ChatChannelRailChannelOut(BaseModel):
    id: str
    name: str
    unread: int
    blocked: bool
    sealed: bool
    mentioned: bool = False
    kind: str | None = None
    agent_channel: bool = False


class ChatChannelRailAgentOut(BaseModel):
    agent_id: str
    agent_name: str
    runnable: bool
    can_create_channel: bool
    channels: list[ChatChannelRailChannelOut]


class ChatChannelRailOut(BaseModel):
    source: Literal["server"] = "server"
    data: list[ChatChannelRailAgentOut]


class ChatChannelAgentOptionOut(BaseModel):
    id: str
    slug: str | None = None
    name: str
    description: str | None = None


class ChatChannelAgentOptionsOut(BaseModel):
    source: Literal["server"] = "server"
    data: list[ChatChannelAgentOptionOut]


class ChatChannelScopeOptionOut(BaseModel):
    id: str
    name: str


class ChatChannelScopePackageOptionOut(ChatChannelScopeOptionOut):
    table_count: int


class ChatChannelScopeOptionsOut(BaseModel):
    source: Literal["server"] = "server"
    data_packages: list[ChatChannelScopePackageOptionOut]
    tables: list[ChatChannelScopeOptionOut]
    collections: list[ChatChannelScopeOptionOut]


class ChatChannelAgentChannelOut(BaseModel):
    id: str
    name: str


class ChatChannelAllowAgentOut(BaseModel):
    agent_id: str
    allowed: bool
    channel_count: int
    channels: list[ChatChannelAgentChannelOut] = Field(default_factory=list)


class ChatChannelAdminOut(BaseModel):
    id: str
    name: str
    agent_id: str
    created_by_user_id: str
    created_at: datetime
    archived_at: datetime | None = None
    sealed_reason: str | None = None


class ChatChannelAdminListOut(BaseModel):
    source: Literal["server"] = "server"
    data: list[ChatChannelAdminOut]


def _error(status: int, code: str, **extra: Any) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, **extra})


def _person(
    request: Request,
    user: dict = Depends(require_person_credential),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> dict:
    if agent_id_from_request(request) is not None:
        raise _error(403, "agent_pat_not_allowed")
    from app.auth.view_as import active_ticket

    if active_ticket() is not None:
        raise _error(403, "channel_not_available_in_view_as")
    if not can_access(user["id"], ResourceType.CHAT.value, "chat", conn):
        raise _error(403, "chat_access_denied")
    return user


def _agent_summary(agent_id: str) -> dict:
    agent = agents_repo().get_by_id(agent_id) or {}
    return {"agent_slug": agent.get("slug"), "agent_name": agent.get("name")}


def _channel_view(channel: dict, *, role: str | None = None, **extra: Any) -> dict:
    return {
        "id": channel["id"],
        "name": channel["name"],
        "description": channel["description"],
        "agent_id": channel["agent_id"],
        "created_by_user_id": channel["created_by_user_id"],
        "created_at": channel["created_at"],
        "archived_at": channel["archived_at"],
        "role": role,
        "context_mode": channel.get("context_mode") or "floor",
        "kind": channel.get("kind"),
        "main_thread_id": channel.get("main_thread_id"),
        "artifact_id": channel.get("artifact_id"),
        "source_conversation_id": channel.get("source_conversation_id"),
        **_agent_summary(channel["agent_id"]),
        **extra,
    }


def _turn_dict(turn: dict) -> dict:
    return {
        "id": turn["id"],
        "thread_id": turn["thread_id"],
        "channel_id": turn["channel_id"],
        "kind": turn["kind"],
        "status": turn["status"],
        "actor_user_id": turn["actor_user_id"],
        "refusal_code": turn["refusal_code"],
        "created_at": turn["created_at"],
        "ended_at": turn["ended_at"],
    }


def _turn_view(turn: dict | None) -> dict | None:
    if turn is None:
        return None
    return {**_turn_dict(turn), "actor_name": _names({turn["actor_user_id"]}).get(turn["actor_user_id"])}


def _thread_view(thread: dict, turn: dict | None = None, read_seq: int | None = None) -> dict:
    last_seq = int(thread["message_seq"])
    read = last_seq if read_seq is None else min(int(read_seq), last_seq)
    return {
        "id": thread["id"],
        "channel_id": thread["channel_id"],
        "title": thread["title"],
        "started_by_user_id": thread["started_by_user_id"],
        "message_count": int(thread["message_seq"]),
        "created_at": thread["created_at"],
        "last_message_at": thread["last_message_at"],
        "closed_at": thread["closed_at"],
        "turn": _turn_view(turn),
        "read_seq": read,
        "unread": last_seq - read,
        "member_session_user_id": thread.get("member_session_user_id"),
    }


def _read_seqs(user_id: str, thread_ids: list[str]) -> dict[str, int]:
    return {r["thread_id"]: r["read_seq"] for r in chat_channel_repo().read_state(user_id, thread_ids=thread_ids)}


def _message_view(message: dict, names: dict[str, str | None], agent_names: dict[str, str] | None = None) -> dict:
    agent_id = message.get("agent_id")
    subject = member_note_subject(message["body"]) if message["author_kind"] == "system" else None
    return {
        "id": message["id"],
        "thread_id": message["thread_id"],
        "seq": int(message["seq"]),
        "author_kind": message["author_kind"],
        "author_user_id": message["author_user_id"],
        "author_name": names.get(message["author_user_id"]) if message["author_user_id"] else None,
        "agent_id": agent_id,
        "agent_name": (agent_names or {}).get(agent_id) if agent_id else None,
        "body": message["body"],
        "subject_name": names.get(subject) if subject else None,
        "mentions_agent": bool(message["mentions_agent"]),
        "turn_id": message["turn_id"],
        "created_at": message["created_at"],
        "imported_from_conversation_id": message.get("imported_from_conversation_id"),
        "from_thread_id": message.get("from_thread_id"),
        "on_behalf_of_user_id": message.get("on_behalf_of_user_id"),
        "reply_to_message_id": message.get("reply_to_message_id"),
    }


def _agent_channel_ids(channel_ids: list[str]) -> set[str]:
    try:
        from src.agent_exchanges.settings import enabled

        if not enabled() or not channel_ids:
            return set()
        from src.repositories import agent_exchanges_repo

        return agent_exchanges_repo().agent_channel_ids(channel_ids)
    except Exception:
        logger.warning("channel rail: agent channels unreadable", exc_info=True)
        return set()


def _agent_names(agent_ids: set[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for agent_id in agent_ids:
        agent = agents_repo().get_by_id(agent_id)
        if agent is None:
            continue
        owner = users_repo().get_by_id(str(agent.get("owner_user_id") or "")) or {}
        owner_name = owner.get("name") or (owner.get("email") or "").split("@", 1)[0]
        name = str(agent.get("name") or agent.get("slug") or "Agent")
        out[agent_id] = f"{name} ({owner_name})" if owner_name else name
    return out


def _names(user_ids: set[str]) -> dict[str, str | None]:
    info = users_repo().get_info_by_ids(sorted(user_ids))
    out: dict[str, str | None] = {}
    for user_id in user_ids:
        row = info.get(user_id) or {}
        out[user_id] = row.get("name") or (row.get("email") or "").split("@", 1)[0] or None
    return out


def _channel_ctx(channel_id: str, user: dict, *, require_readable: bool) -> tuple[dict, dict, list[dict]]:
    repo = chat_channel_repo()
    channel = repo.get_channel(channel_id)
    member = rules.channel_member(channel_id, user["id"]) if channel is not None else None
    if channel is None or member is None:
        raise _error(404, "channel_not_found")
    items = repo.list_scope_items(channel_id)
    channel, cancelled = rules.reconcile_channel(channel_id, channel=channel, items=items)
    channel_turns.schedule_revocation(cancelled)
    if require_readable:
        refusal = rules.readable_refusal(channel, user["id"], items)
        if refusal is not None:
            raise _error(ADMISSION_STATUS.get(refusal[0], 409), refusal[0])
    return channel, member, items


def _require_role(member: dict, *roles: str) -> None:
    if member["role"] not in roles:
        raise _error(403, "channel_role_required", required=sorted(roles))


def _thread_visible(thread: dict, user_id: str) -> bool:
    owner = thread.get("member_session_user_id")
    return not owner or owner == user_id


def _turn_visible(turn: dict, user_id: str) -> bool:
    thread = chat_channel_repo().get_thread(turn["thread_id"])
    return thread is not None and _thread_visible(thread, user_id)


def _thread_ctx(thread_id: str, user: dict, *, require_readable: bool = True) -> tuple[dict, dict, dict, list[dict]]:
    repo = chat_channel_repo()
    thread = repo.get_thread(thread_id)
    if thread is None or not _thread_visible(thread, user["id"]):
        raise _error(404, "thread_not_found")
    try:
        channel, member, items = _channel_ctx(thread["channel_id"], user, require_readable=require_readable)
    except HTTPException as exc:
        if isinstance(exc.detail, dict) and exc.detail.get("code") == "channel_not_found":
            raise _error(404, "thread_not_found") from exc
        raise
    return thread, channel, member, items


def _audit(user: dict, action: str, resource: str, params: dict | None = None) -> None:
    log_safe(user_id=user["id"], action=action, resource=resource, params=params or {})


def _lookup_user(email: str) -> dict | None:
    users = users_repo()
    return users.get_by_email(email) or users.get_by_email_ci(email)


@router.get("/chat-channels", response_model=ChatChannelListOut)
def list_channels(include_archived: bool = False, user: dict = Depends(_person)) -> dict:
    """The channels the caller is a member of, newest first. Archived channels only with `include_archived`."""
    repo = chat_channel_repo()
    rows = repo.list_channels_for_user(user["id"], include_archived=include_archived)
    data = []
    for channel in rows:
        member = repo.get_member(channel["id"], user["id"])
        data.append(_channel_view(channel, role=member["role"] if member else None))
    return {"source": "server", "data": data}


@router.get("/chat-channels/rail", response_model=ChatChannelRailOut)
def channel_rail(user: dict = Depends(_person)) -> dict:
    """The caller's channels grouped by the agent they share, for the navigation rail: per channel the number of unread messages in the threads the caller can currently read (none while the channel is sealed for them or they lost part of its data), whether an unread message mentions the caller (`mentioned`), and whether the agent is paused (`blocked`) or the history is hidden (`sealed`). Channels the caller left or was removed from never appear."""
    repo = chat_channel_repo()
    channels = repo.list_channels_for_user(user["id"])
    channel_ids = [c["id"] for c in channels]
    states = repo.read_state(user["id"], channel_ids=channel_ids)
    mentions_by_channel = repo.unread_mention_counts(user["id"], channel_ids)
    unread_by_channel: dict[str, int] = {}
    for row in states:
        if not row["closed"]:
            unread_by_channel[row["channel_id"]] = unread_by_channel.get(row["channel_id"], 0) + row["unread"]
    from src.agent_scope_intersection import reach_resolver

    items_by_channel = repo.list_scope_items_for_channels(channel_ids)
    policy = rules.policy_states([i for items in items_by_channel.values() for i in items])
    agents = agents_repo().get_by_ids(sorted({c["agent_id"] for c in channels}))
    rules.prime_agents({agent_id: agents.get(agent_id) for agent_id in {c["agent_id"] for c in channels}})
    runnable_ids = runnable_agent_ids(user["id"], agents)
    agent_channel_ids = _agent_channel_ids(channel_ids)
    groups: dict[str, dict] = {}
    reach = reach_resolver()
    for channel in channels:
        items = items_by_channel[channel["id"]]
        sealed = bool(rules.sealed_item_keys(items, policy))
        refusal = rules.readable_refusal(
            channel, user["id"], items, reach=reach, chat_allowed=True, states=policy, member_known=True
        )
        readable = refusal is None
        blocked = not sealed and (
            (refusal is not None and refusal[0] == "channel_scope_not_shared")
            or _paused_for_rail(channel, items, policy)
        )
        group = groups.get(channel["agent_id"])
        if group is None:
            agent = agents.get(channel["agent_id"]) or {}
            runnable = channel["agent_id"] in runnable_ids
            group = groups[channel["agent_id"]] = {
                "agent_id": channel["agent_id"],
                "agent_name": agent.get("name") or "Agent",
                "runnable": runnable,
                "can_create_channel": runnable and rules.agent_unavailable_code(channel["agent_id"]) is None,
                "channels": [],
            }
        group["channels"].append(
            {
                "id": channel["id"],
                "name": channel["name"],
                "unread": unread_by_channel.get(channel["id"], 0) if readable else 0,
                "mentioned": readable and mentions_by_channel.get(channel["id"], 0) > 0,
                "blocked": blocked,
                "sealed": sealed,
                "kind": channel.get("kind"),
                "agent_channel": channel["id"] in agent_channel_ids,
            }
        )
    data = sorted(groups.values(), key=lambda g: (g["agent_name"].lower(), g["agent_id"]))
    return {"source": "server", "data": data}


@router.get("/chat-channels/agent-options", response_model=ChatChannelAgentOptionsOut)
def channel_agent_options(user: dict = Depends(_person)) -> dict:
    """The agents the caller may seat in a new channel: agents they own or have been granted, that are available and that their owner allows in channels."""
    return {
        "source": "server",
        "data": [
            {"id": a["id"], "slug": a.get("slug"), "name": a["name"], "description": a.get("description")}
            for a in rules.runnable_channel_agents(user["id"])
        ],
    }


@router.get("/chat-channels/agent-options/{agent_ref}/scope", response_model=ChatChannelScopeOptionsOut)
def channel_scope_options(agent_ref: str, user: dict = Depends(_person)) -> dict:
    """What the caller may declare as the scope of a new channel with this agent: the data packages, tables and collections that both the caller and the agent reach, leaving out any item with a row-level policy or per-document access. A package is listed only when every table in it qualifies."""
    agent = agents_repo().get_runnable_by_slug(user["id"], agent_ref)
    if agent is None or agent.get("deleted_at") is not None:
        raise _error(404, "agent_not_found")
    code = rules.agent_unavailable_code(agent["id"])
    if code is not None:
        raise _error(403 if code == "agent_not_allowed_in_channels" else 409, code)
    return {"source": "server", **rules.scope_options(user["id"], agent["id"])}


@router.post("/chat-channels", response_model=ChatChannelOut, status_code=201)
def create_channel(body: ChatChannelCreateBody, user: dict = Depends(_person)) -> dict:
    """Create a channel with one shared agent and a fixed data scope. The caller becomes its owner. The agent must be runnable by the caller and its owner must allow channels (`403 agent_not_allowed_in_channels`). The scope (data packages, tables, collections) is expanded once into concrete items; every item must be reachable by the caller and the agent, and none may carry a row-level policy or per-document access (`422 scope_item_restricted`). An empty scope is allowed: the agent then uses no table or collection in the channel."""
    from src.agent_scope_intersection import resolve_agent_authority

    if body.context_mode == "contributed":
        if not channel_config.shared_context_enabled():
            raise _error(404, "channel_shared_context_disabled")
        if body.scope:
            raise _error(422, "scope_not_used_in_contributed_mode")
    source = _copy_source(body, user)
    agent = agents_repo().get_runnable_by_slug(user["id"], body.agent)
    if agent is None or agent.get("deleted_at") is not None:
        raise _error(404, "agent_not_found")
    code = rules.agent_unavailable_code(agent["id"])
    if code is not None:
        raise _error(403 if code == "agent_not_allowed_in_channels" else 409, code)
    try:
        items = rules.expand_scope([item.model_dump() for item in body.scope], limit=channel_config.max_scope_items())
    except rules.ScopeError as exc:
        raise _error(422, exc.code, **exc.detail) from exc
    gaps = rules.reach_gaps([user["id"]], items)
    if user["id"] in gaps:
        raise _error(422, "member_lacks_scope", items=gaps[user["id"]])
    authority = resolve_agent_authority(agent["id"])
    outside = [
        rules.item_key(i) for i in items if i["resource_id"] not in authority.get(i["resource_type"], frozenset())
    ]
    if outside:
        raise _error(422, "scope_item_not_in_agent_authority", items=outside)
    channel = chat_channel_repo().create_channel(
        name=body.name,
        description=body.description.strip(),
        agent_id=agent["id"],
        created_by_user_id=user["id"],
        scope_items=items,
        context_mode=body.context_mode,
    )
    _audit(
        user,
        "chat_channel.create",
        f"chat_channel:{channel['id']}",
        {"agent_id": agent["id"], "scope_items": len(items), "context_mode": body.context_mode},
    )
    copied = _copy_into(channel, source, body.copy_from, user) if source is not None else None
    return _channel_view(channel, role=pg.ROLE_OWNER, copied=copied)


@router.get("/chat-channels/{channel_id}", response_model=ChatChannelOut)
def get_channel(channel_id: str, user: dict = Depends(_person)) -> dict:
    """One channel the caller belongs to with its live status: `open`, `blocked` (a member lost part of the data, the agent is paused), `sealed` (a row-level policy or per-document access was added to a scope item, history is hidden), `agent_unavailable` or `archived`. Owners and managers also see who and which item; members see the status only. `can_ask_agent` says whether the caller may @mention the agent right now and `ask_agent_refusal` carries the reason when not."""
    channel, member, items = _channel_ctx(channel_id, user, require_readable=False)
    repo = chat_channel_repo()
    members = repo.list_members(channel_id)
    state = rules.evaluate_channel(channel, members, items)
    ask_refusal = rules.turn_conditions(
        channel,
        members,
        user["id"],
        items,
        problems=None if state.status in (rules.STATUS_SEALED, rules.STATUS_ARCHIVED) else state.problems,
    )
    extra: dict[str, Any] = {
        "status": state.status,
        "member_count": len(members),
        "viewer_user_id": user["id"],
        "can_ask_agent": ask_refusal is None,
        "ask_agent_refusal": ask_refusal[0] if ask_refusal else None,
    }
    if member["role"] in (pg.ROLE_OWNER, pg.ROLE_MANAGER):
        extra["problems"] = [
            {
                "user_id": uid,
                "email": (users_repo().get_by_id(uid) or {}).get("email"),
                "reason": problem["reason"],
                "items": problem["items"],
            }
            for uid, problem in sorted(state.problems.items())
        ]
        extra["sealed_items"] = state.sealed_items
    return _channel_view(channel, role=member["role"], **extra)


@router.patch("/chat-channels/{channel_id}", response_model=ChatChannelOut)
def update_channel(channel_id: str, body: ChatChannelUpdateBody, user: dict = Depends(_person)) -> dict:
    """Rename a channel, change its description or archive it (owners and managers). Archiving is final: the channel becomes read-only and its running turn is cancelled; a rename or a new description of an archived channel is `409 channel_archived`."""
    channel, member, _items = _channel_ctx(channel_id, user, require_readable=False)
    _require_role(member, pg.ROLE_OWNER, pg.ROLE_MANAGER)
    if body.archived is False:
        raise _error(422, "unarchive_not_supported")
    if body.name is None and body.description is None and body.archived is None:
        raise _error(422, "nothing_to_update")
    repo = chat_channel_repo()
    renames = body.name is not None or body.description is not None
    if renames and channel["archived_at"] is not None:
        raise _error(409, "channel_archived")
    if body.archived:
        _end_session_artifact_access(channel)
    try:
        if renames:
            channel = repo.update_channel(channel_id, name=body.name, description=body.description)
            _audit(user, "chat_channel.update", f"chat_channel:{channel_id}", {})
        if body.archived:
            channel, cancelled = repo.archive_channel(channel_id)
            _audit(user, "chat_channel.archive", f"chat_channel:{channel_id}", {"cancelled_turns": len(cancelled)})
            channel_turns.schedule_revocation(cancelled)
    except pg.ChannelNotFound as exc:
        raise _error(404, "channel_not_found") from exc
    except pg.ChannelArchived as exc:
        raise _error(409, "channel_archived") from exc
    return _channel_view(channel, role=member["role"])


@router.delete("/chat-channels/{channel_id}", status_code=204)
def delete_channel(channel_id: str, user: dict = Depends(_person)) -> Response:
    """Erase a channel for good: threads, messages, the agent's seats, turns and scope (owners only). A Collaborative Session's members lose the editor access it gave them to its artifact first (`503 artifact_access_not_revoked` when that fails: the channel is kept, and retrying finishes the job)."""
    _channel, member, _items = _channel_ctx(channel_id, user, require_readable=False)
    _require_role(member, pg.ROLE_OWNER)
    _erase_channel(channel_id)
    _audit(user, "chat_channel.delete", f"chat_channel:{channel_id}", {})
    return Response(status_code=204)


def _end_session_artifact_access(channel: dict) -> None:
    from src.chat_channels.collaborative import CollaborativeError, revoke_artifact_access_of_members
    from src.chat_channels.contributions import is_collaborative

    if not is_collaborative(channel):
        return
    try:
        revoke_artifact_access_of_members(channel)
    except CollaborativeError as exc:
        raise _error(exc.status, exc.code, **exc.detail) from exc


def _erase_channel(channel_id: str) -> None:
    repo = chat_channel_repo()
    channel = repo.get_channel(channel_id)
    if channel is not None:
        _end_session_artifact_access(channel)
    running = repo.running_turns(channel_id=channel_id)
    seat_ids = repo.delete_channel(channel_id)
    channel_turns.schedule_revocation(
        [{**turn, "status": "cancelled", "refusal_code": "channel_deleted"} for turn in running], seat_ids=seat_ids
    )


@router.get("/chat-channels/{channel_id}/members", response_model=ChatChannelMemberListOut)
def list_members(channel_id: str, user: dict = Depends(_person)) -> dict:
    """The channel's current members with their roles."""
    _channel_ctx(channel_id, user, require_readable=False)
    members = chat_channel_repo().list_members(channel_id)
    info = users_repo().get_info_by_ids([m["user_id"] for m in members])
    data = []
    for member in members:
        row = info.get(member["user_id"]) or {}
        data.append(
            {
                "user_id": member["user_id"],
                "email": row.get("email"),
                "name": row.get("name"),
                "role": member["role"],
                "joined_at": member["joined_at"],
            }
        )
    return {"source": "server", "data": data}


@router.post("/chat-channels/{channel_id}/members", response_model=ChatChannelMemberOut, status_code=201)
def add_member(channel_id: str, body: ChatChannelAddMemberBody, user: dict = Depends(_person)) -> dict:
    """Add one person by email (owners and managers; only owners add owners). The person must exist, be active, hold chat access and reach every item of the channel's scope now: `422 member_lacks_scope` names the missing items, `422 member_lacks_chat` and `422 user_not_found` say why not. `409 member_limit_reached` at the configured maximum."""
    from src.chat_channels.contributions import is_collaborative

    channel, member, items = _channel_ctx(channel_id, user, require_readable=False)
    _require_role(member, pg.ROLE_OWNER, pg.ROLE_MANAGER)
    if is_collaborative(channel):
        raise _error(409, "collaborative_session_needs_invitation")
    if body.role == pg.ROLE_OWNER and member["role"] != pg.ROLE_OWNER:
        raise _error(403, "channel_role_required", required=[pg.ROLE_OWNER])
    if channel["archived_at"] is not None:
        raise _error(409, "channel_archived")
    if rules.sealed_item_keys(items):
        raise _error(409, "channel_sealed")
    person = _lookup_user(body.email.strip())
    if person is None or not bool(person.get("active", True)):
        raise _error(422, "user_not_found")
    if not can_access(person["id"], ResourceType.CHAT.value, "chat", None):
        raise _error(422, "member_lacks_chat")
    gaps = rules.reach_gaps([person["id"]], items)
    if person["id"] in gaps:
        raise _error(422, "member_lacks_scope", items=gaps[person["id"]])
    try:
        added = chat_channel_repo().add_member(
            channel_id,
            person["id"],
            role=body.role,
            added_by_user_id=user["id"],
            max_members=channel_config.max_members(),
        )
    except pg.MemberLimitReached as exc:
        raise _error(409, "member_limit_reached", limit=exc.limit) from exc
    except pg.ChannelArchived as exc:
        raise _error(409, "channel_archived") from exc
    _audit(
        user,
        "chat_channel.member_add",
        f"chat_channel:{channel_id}",
        {"member_user_id": person["id"], "role": added["role"]},
    )
    return {
        "user_id": person["id"],
        "email": person.get("email"),
        "name": person.get("name"),
        "role": added["role"],
        "joined_at": added["joined_at"],
    }


@router.patch("/chat-channels/{channel_id}/members/{member_user_id}", response_model=ChatChannelMemberOut)
def set_member_role(
    channel_id: str, member_user_id: str, body: ChatChannelMemberRoleBody, user: dict = Depends(_person)
) -> dict:
    """Change a member's role (owners only). `409 last_owner` when it would leave the channel without an owner."""
    _channel, member, _items = _channel_ctx(channel_id, user, require_readable=False)
    _require_role(member, pg.ROLE_OWNER)
    try:
        changed = chat_channel_repo().set_member_role(channel_id, member_user_id, body.role)
    except pg.MemberNotFound as exc:
        raise _error(404, "member_not_found") from exc
    except pg.LastOwner as exc:
        raise _error(409, "last_owner") from exc
    row = users_repo().get_by_id(member_user_id) or {}
    _audit(
        user,
        "chat_channel.member_role",
        f"chat_channel:{channel_id}",
        {"member_user_id": member_user_id, "role": body.role},
    )
    return {
        "user_id": member_user_id,
        "email": row.get("email"),
        "name": row.get("name"),
        "role": changed["role"],
        "joined_at": changed["joined_at"],
    }


@router.delete("/chat-channels/{channel_id}/members/{member_user_id}", status_code=204)
def remove_member(channel_id: str, member_user_id: str, user: dict = Depends(_person)) -> Response:
    """Remove a member, or leave the channel yourself. Owners and managers remove others (only owners remove owners); access ends at once, past messages stay attributed and a running turn started by the removed person is cancelled. In a Collaborative Session their harness stops first and their editor access to the session's artifact ends too, and the main session gets a `member_left:<user_id>` or `member_removed:<user_id>` note. If that editor access cannot be removed, someone removing another member gets `503 artifact_access_not_revoked`: the member stays with their harness stopped, and retrying finishes it. A person leaving themselves still leaves, and the audit row records `artifact_access_revoke_failed: true`. `409 last_owner` when the last owner would go."""
    from src.chat_channels.collaborative import CollaborativeError, note_member_gone, revoke_artifact_access
    from src.chat_channels.contributions import is_collaborative

    _channel, member, _items = _channel_ctx(channel_id, user, require_readable=False)
    leaving = member_user_id == user["id"]
    if not leaving:
        _require_role(member, pg.ROLE_OWNER, pg.ROLE_MANAGER)
        target = chat_channel_repo().get_member(channel_id, member_user_id)
        if target is not None and target["role"] == pg.ROLE_OWNER and member["role"] != pg.ROLE_OWNER:
            raise _error(403, "channel_role_required", required=[pg.ROLE_OWNER])
    collaborative = is_collaborative(_channel)
    revoked = False
    ended_first = 0
    if collaborative and not leaving:
        ended_first = _end_contributions_of(_channel, member_user_id, user)
        try:
            revoked = revoke_artifact_access(_channel, member_user_id)
        except CollaborativeError as exc:
            raise _error(exc.status, exc.code, **exc.detail) from exc
    try:
        cancelled = chat_channel_repo().remove_member(channel_id, member_user_id)
    except pg.MemberNotFound as exc:
        raise _error(404, "member_not_found") from exc
    except pg.LastOwner as exc:
        raise _error(409, "last_owner") from exc
    ended = ended_first
    try:
        channel_turns.schedule_revocation(cancelled)
        ended += _end_contributions_of(_channel, member_user_id, user)
    except Exception:
        if not leaving:
            raise
        logger.warning("channel %s: follow-up after %s left failed", channel_id, member_user_id, exc_info=True)
    revoke_failed = False
    if collaborative and leaving:
        try:
            revoked = revoke_artifact_access(_channel, member_user_id)
        except CollaborativeError:
            revoke_failed = True
            logger.warning("channel %s: %s left but keeps editor access to its artifact", channel_id, member_user_id)
    if collaborative:
        note_member_gone(_channel, member_user_id, left=leaving)
    _audit(
        user,
        "chat_channel.member_remove",
        f"chat_channel:{channel_id}",
        {
            "member_user_id": member_user_id,
            "left": leaving,
            "cancelled_turns": len(cancelled),
            "withdrawn_contributions": ended,
            "artifact_access_revoked": revoked,
            "artifact_access_revoke_failed": revoke_failed,
        },
    )
    return Response(status_code=204)


def _copy_source(body: ChatChannelCreateBody, user: dict) -> dict | None:
    from src.chat_channels.contributions import is_contributed

    copy = body.copy_from
    if copy is None:
        return None
    if body.context_mode != "contributed":
        raise _error(422, "copy_from_requires_contributed_mode")
    source = chat_channel_repo().get_channel(copy.channel_id)
    if source is None or rules.channel_member(copy.channel_id, user["id"]) is None:
        raise _error(404, "channel_not_found", id=copy.channel_id)
    if not is_contributed(source):
        raise _error(409, "channel_not_contributed", id=copy.channel_id)
    if copy.own_contributions and not copy.consent:
        raise _error(422, "contribution_consent_required")
    return source


def _copy_into(channel: dict, source: dict, copy: ChatChannelCopyFromIn, user: dict) -> dict:
    from app.api.chat_channel_contributions import copy_own_contributions
    from src.repositories import chat_channel_contributions_repo

    repo = chat_channel_repo()
    report: dict[str, Any] = {"from_channel_id": source["id"], "policy": False, "members_added": 0, "contributions": 0}
    if copy.policy:
        policy = chat_channel_contributions_repo().get_policy(source["id"])
        chat_channel_contributions_repo().put_policy(
            channel["id"],
            allowed_kinds=policy.get("allowed_kinds"),
            contributors=policy.get("contributors") or "members",
            approval_required=bool(policy.get("approval_required")),
            updated_by_user_id=user["id"],
        )
        report["policy"] = True
    if copy.members:
        for member in repo.list_members(source["id"]):
            if member["user_id"] == user["id"]:
                continue
            if not rules.user_is_active(member["user_id"]) or not can_access(
                member["user_id"], ResourceType.CHAT.value, "chat", None
            ):
                continue
            try:
                repo.add_member(
                    channel["id"],
                    member["user_id"],
                    role=member["role"],
                    added_by_user_id=user["id"],
                    max_members=channel_config.max_members(),
                )
            except pg.MemberLimitReached:
                break
            _audit(
                user,
                "chat_channel.member_add",
                f"chat_channel:{channel['id']}",
                {"member_user_id": member["user_id"], "role": member["role"], "copied_from": source["id"]},
            )
            report["members_added"] += 1
    if copy.own_contributions:
        owner = repo.get_member(channel["id"], user["id"])
        try:
            report["contributions"] = len(
                copy_own_contributions(channel, owner, user, source["id"], None, consent=copy.consent)
            )
        except HTTPException as exc:
            report["contributions_refused"] = exc.detail
    return report


def _end_contributions_of(channel: dict, member_user_id: str, user: dict) -> int:
    from src.chat_channels.contributions import REASON_LEFT, is_contributed
    from src.repositories import chat_channel_contributions_repo

    if not is_contributed(channel):
        return 0
    ended = chat_channel_contributions_repo().end_for_contributor(
        channel["id"], member_user_id, reason=REASON_LEFT, by_user_id=user["id"]
    )
    for row in ended:
        _audit(
            user,
            "chat_channel.contribution_withdraw",
            f"chat_channel:{channel['id']}",
            {"contribution_id": row["id"], "kind": row["kind"], "reason": REASON_LEFT},
        )
    return len(ended)


def _tool_calls(channel: dict, page: list[dict], viewer_id: str) -> dict[str, list[dict]]:
    from src.chat_channels.contributions import is_contributed
    from src.repositories import chat_channel_contributions_repo

    if not is_contributed(channel):
        return {}
    turn_ids = [m["turn_id"] for m in page if m.get("author_kind") == "agent" and m.get("turn_id")]
    if not turn_ids:
        return {}
    repo = chat_channel_contributions_repo()
    calls = repo.tool_calls_for_turns(turn_ids)
    if not calls:
        return {}
    rows = {c["id"]: c for c in repo.list_for_channel(channel["id"], include_ended=True)}
    names = _names({c["contributor_user_id"] for cs in calls.values() for c in cs if c.get("contributor_user_id")})
    out: dict[str, list[dict]] = {}
    for turn_id, items in calls.items():
        out[turn_id] = [
            {
                "id": c["id"],
                "tool": c["tool"],
                "contribution_id": c.get("contribution_id"),
                "contribution_title": (rows.get(c.get("contribution_id") or "") or {}).get("title"),
                "contributed_by_user_id": c.get("contributor_user_id"),
                "contributed_by_name": names.get(c.get("contributor_user_id") or ""),
                "arguments": (c.get("arguments") or {}) if c.get("contributor_user_id") in (None, viewer_id) else {},
                "result_summary": c.get("result_summary") if c.get("contributor_user_id") in (None, viewer_id) else None,
                "status": c["status"],
                "guard_rails": list(c.get("guard_rails") or []),
                "blocked_by": c.get("blocked_by"),
                "classifier_decision": c.get("classifier_decision"),
                "classifier_reason": c.get("classifier_reason"),
                "question_id": c.get("question_id"),
                "created_at": c["created_at"],
            }
            for c in items
        ]
    return out


def _used_contributions(channel: dict, page: list[dict]) -> dict[str, list[dict]]:
    from src.chat_channels.contributions import is_contributed
    from src.repositories import chat_channel_contributions_repo

    if not is_contributed(channel):
        return {}
    turn_ids = [m["turn_id"] for m in page if m.get("author_kind") == "agent" and m.get("turn_id")]
    if not turn_ids:
        return {}
    repo = chat_channel_contributions_repo()
    uses = repo.uses_for_turns(turn_ids)
    rows = {c["id"]: c for c in repo.list_for_channel(channel["id"], include_ended=True)}
    names = _names({c["contributed_by_user_id"] for c in rows.values()})
    out: dict[str, list[dict]] = {}
    for turn_id, ids in uses.items():
        out[turn_id] = [
            {
                "id": cid,
                "kind": rows[cid]["kind"],
                "title": rows[cid]["title"],
                "contributed_by_user_id": rows[cid]["contributed_by_user_id"],
                "contributed_by_name": names.get(rows[cid]["contributed_by_user_id"]),
                "status": rows[cid]["status"],
            }
            for cid in ids
            if cid in rows
        ]
    return out


@router.get("/chat-channels/{channel_id}/scope", response_model=ChatChannelScopeOut)
def get_scope(channel_id: str, user: dict = Depends(_person)) -> dict:
    """The channel's fixed concrete scope: the tables and collections its agent may use, with the item each came from."""
    channel, member, items = _channel_ctx(channel_id, user, require_readable=False)
    if member["role"] not in (pg.ROLE_OWNER, pg.ROLE_MANAGER):
        refusal = rules.readable_refusal(channel, user["id"], items)
        if refusal is not None:
            raise _error(ADMISSION_STATUS.get(refusal[0], 409), refusal[0])
    stored = chat_channel_repo().list_scope_items(channel_id)
    return {
        "source": "server",
        "data": [
            {
                "resource_type": i["resource_type"],
                "resource_id": i["resource_id"],
                "declared_resource_type": i["declared_resource_type"],
                "declared_resource_id": i["declared_resource_id"],
                "policy_state": i["policy_state"],
            }
            for i in stored
        ],
    }


@router.get("/chat-channels/{channel_id}/threads", response_model=ChatChannelThreadListOut)
def list_threads(channel_id: str, include_closed: bool = False, user: dict = Depends(_person)) -> dict:
    """The channel's threads, most recently active first. Closed threads only with `include_closed`."""
    _channel_ctx(channel_id, user, require_readable=True)
    repo = chat_channel_repo()
    threads = [
        t for t in repo.list_threads(channel_id, include_closed=include_closed) if _thread_visible(t, user["id"])
    ]
    reads = _read_seqs(user["id"], [t["id"] for t in threads])
    running = repo.running_turns_for_threads([t["id"] for t in threads])
    data = [_thread_view(t, running.get(t["id"]), reads.get(t["id"], 0)) for t in threads]
    return {"source": "server", "data": data}


@router.post("/chat-channels/{channel_id}/threads", response_model=ChatChannelThreadOut, status_code=201)
def create_thread(channel_id: str, body: ChatChannelCreateThreadBody, user: dict = Depends(_person)) -> dict:
    """Open a thread in the channel (any member). `409 thread_limit_reached` at the configured number of open threads. A Collaborative Session has only its main session and one member session per member: `409 collaborative_session_threads_fixed`."""
    channel, _member, _items = _channel_ctx(channel_id, user, require_readable=True)
    from src.chat_channels.contributions import is_collaborative

    if is_collaborative(channel):
        raise _error(409, "collaborative_session_threads_fixed")
    try:
        thread = chat_channel_repo().create_thread(
            channel_id,
            title=body.title,
            started_by_user_id=user["id"],
            max_open=channel_config.max_open_threads(),
        )
    except pg.ThreadLimitReached as exc:
        raise _error(409, "thread_limit_reached", limit=exc.limit) from exc
    except pg.ChannelArchived as exc:
        raise _error(409, "channel_archived") from exc
    _audit(user, "chat_channel.thread_create", f"chat_channel:{channel_id}", {"thread_id": thread["id"]})
    return _thread_view(thread)


@router.get("/chat-channel-threads/{thread_id}", response_model=ChatChannelThreadOut)
def get_thread(thread_id: str, user: dict = Depends(_person)) -> dict:
    """One thread with its running turn, if any (a contentless working state: the answer appears as a message once it is finished and checked)."""
    thread, _channel, _member, _items = _thread_ctx(thread_id, user)
    return _thread_view(
        thread,
        chat_channel_repo().running_turn_for_thread(thread_id),
        _read_seqs(user["id"], [thread_id]).get(thread_id, 0),
    )


@router.patch("/chat-channel-threads/{thread_id}", response_model=ChatChannelThreadOut)
def update_thread(thread_id: str, body: ChatChannelUpdateThreadBody, user: dict = Depends(_person)) -> dict:
    """Rename, close or reopen a thread (any member). `409 turn_running` while the agent is answering in it, `409 thread_limit_reached` when reopening would pass the open-thread limit. In a Collaborative Session a member session is changed only by its member and the main session only by an owner or manager: `403 channel_role_required`."""
    thread, channel, member, _items = _thread_ctx(thread_id, user)
    if body.title is None and body.closed is None:
        raise _error(422, "nothing_to_update")
    from src.chat_channels.contributions import is_collaborative

    if is_collaborative(channel):
        owner = thread.get("member_session_user_id")
        if owner and owner != user["id"]:
            raise _error(403, "channel_role_required", required=["member_session_owner"])
        if not owner and member["role"] not in (pg.ROLE_OWNER, pg.ROLE_MANAGER):
            raise _error(403, "channel_role_required", required=[pg.ROLE_OWNER, pg.ROLE_MANAGER])
    try:
        updated = chat_channel_repo().update_thread(
            thread_id,
            actor_user_id=user["id"],
            title=body.title,
            closed=body.closed,
            max_open=channel_config.max_open_threads(),
        )
    except pg.TurnRunning as exc:
        raise _error(409, "turn_running") from exc
    except pg.ThreadLimitReached as exc:
        raise _error(409, "thread_limit_reached", limit=exc.limit) from exc
    except pg.ChannelArchived as exc:
        raise _error(409, "channel_archived") from exc
    _audit(
        user,
        "chat_channel.thread_update",
        f"chat_channel:{thread['channel_id']}",
        {"thread_id": thread_id, "closed": body.closed},
    )
    return _thread_view(
        updated,
        chat_channel_repo().running_turn_for_thread(thread_id),
        _read_seqs(user["id"], [thread_id]).get(thread_id, 0),
    )


@router.get("/chat-channel-threads/{thread_id}/messages", response_model=ChatChannelMessageListOut)
def list_messages(thread_id: str, after_seq: int = 0, limit: int = 100, user: dict = Depends(_person)) -> dict:
    """One page of the thread's messages in order, after `after_seq`. The agent's answers are the messages whose `author_kind` is `agent`; `system` messages are typed notes (`turn_failed:<code>`, `answer_withheld:<code>`, `member_joined:<user_id>`, `member_left:<user_id>`, `member_removed:<user_id>`) that carry no content; a member note's `subject_name` names the person it is about. A message imported from the conversation a Collaborative Session was promoted from carries `imported_from_conversation_id`. In `tool_calls`, a call to another member's item shows no `arguments` or `result_summary`: only that member reads them. `limit` is 1 to 200."""
    check_limit(limit, channel_config.MAX_PAGE_SIZE)
    if limit < 1 or after_seq < 0:
        raise HTTPException(
            status_code=400,
            detail={"error": "invalid_query", "message": "limit must be at least 1 and after_seq not negative"},
        )
    thread, channel, _member, _items = _thread_ctx(thread_id, user)
    if _MESSAGES_READ_GATE.should_log((user["id"], thread_id)):
        _audit(user, "chat_channel.messages_read", f"chat_channel:{channel['id']}", {"thread_id": thread_id})
    repo = chat_channel_repo()
    rows = repo.list_messages(thread_id, after_seq=after_seq, limit=limit + 1)
    more = len(rows) > limit
    page = rows[:limit]
    names = _names(
        {m["author_user_id"] for m in page if m["author_user_id"]}
        | {s for m in page if m["author_kind"] == "system" and (s := member_note_subject(m["body"]))}
    )
    agent_names = _agent_names({m["agent_id"] for m in page if m.get("agent_id")})
    last_seq = max(int(thread["message_seq"]), int(page[-1]["seq"]) if page else 0)
    used = _used_contributions(channel, page)
    calls = _tool_calls(channel, page, user["id"])
    views = [_message_view(m, names, agent_names) for m in page]
    for view in views:
        if view["author_kind"] == "agent" and view["turn_id"] in used:
            view["contributions_used"] = used[view["turn_id"]]
        if view["author_kind"] == "agent" and view["turn_id"] in calls:
            view["tool_calls"] = calls[view["turn_id"]]
    return {
        "source": "server",
        "data": views,
        "has_more": more,
        "next_after_seq": int(page[-1]["seq"]) if more and page else None,
        "last_seq": last_seq,
        "read_seq": min(_read_seqs(user["id"], [thread_id]).get(thread_id, 0), last_seq),
        "thread_closed": thread["closed_at"] is not None,
        "turn": _turn_view(repo.running_turn_for_thread(thread_id)),
    }


def _cached_readable_refusal(channel_id: str, user_id: str) -> str | None:
    key = (user_id, channel_id)
    hit, code = _readable_refusals.get(key)
    if hit:
        return code
    repo = chat_channel_repo()
    channel = repo.get_channel(channel_id)
    if channel is None:
        return "channel_not_found"
    refusal = rules.readable_refusal(channel, user_id, repo.list_scope_items(channel_id))
    if refusal is not None:
        return refusal[0]
    _readable_refusals.put(key, None)
    return None


@router.get("/chat-channel-threads/{thread_id}/state", response_model=ChatChannelThreadStateOut)
def get_thread_state(thread_id: str, user: dict = Depends(_person)) -> dict:
    """The content-free state of a thread for a client that polls: its last message number, the caller's read position, whether it is closed, and the turn running in it, if any. It checks the switch, the credential and the caller's live membership on every call; a grant to read the channel's data is remembered for at most a minute, so a change that takes it away is seen by the next call to `messages`, which always checks, while a refusal is never remembered and is lifted by the next call once access is back. A client reads the messages only when this state moved."""
    state = chat_channel_repo().thread_state(thread_id, user["id"])
    if state is None:
        raise _error(404, "thread_not_found")
    code = _cached_readable_refusal(state["channel_id"], user["id"])
    if code is not None:
        raise _error(ADMISSION_STATUS.get(code, 409), "thread_not_found" if code == "channel_not_found" else code)
    return {
        "source": "server",
        "last_seq": state["last_seq"],
        "read_seq": state["read_seq"],
        "thread_closed": state["thread_closed"],
        "turn": state["turn"],
    }


@router.post("/chat-channel-threads/{thread_id}/read", response_model=ChatChannelReadOut)
def mark_thread_read(thread_id: str, body: ChatChannelReadBody, user: dict = Depends(_person)) -> dict:
    """Record that the caller has read the thread up to message `seq`. Only a member who can read the thread may do it. The mark only moves forward, and a `seq` beyond the thread's last message is refused (`422 read_beyond_thread`). The effective read position never falls below the thread's last message at the moment the caller joined the channel."""
    _thread_ctx(thread_id, user)
    repo = chat_channel_repo()
    try:
        read_seq = repo.mark_read(thread_id, user["id"], body.seq)
    except pg.ReadBeyondThread as exc:
        raise _error(422, "read_beyond_thread", last_seq=exc.last_seq) from exc
    except pg.ThreadNotFound as exc:
        raise _error(404, "thread_not_found") from exc
    except pg.MemberNotFound as exc:
        raise _error(404, "thread_not_found") from exc
    thread = repo.get_thread(thread_id)
    last_seq = int(thread["message_seq"]) if thread else read_seq
    return {"thread_id": thread_id, "read_seq": read_seq, "last_seq": last_seq, "unread": max(last_seq - read_seq, 0)}


def _mentions(text: str, slug: str | None) -> bool:
    return person_mentions.agent_mentioned(text, slug)


def _mention_resolver(text: str, author_id: str, agent_slug: str | None, channel: dict) -> Any:
    allowed: set[str] = set()
    if "@" in text:
        users = users_repo()
        members = chat_channel_repo().list_members(channel["id"])
        emails = {m["user_id"]: email for m in members if (email := (users.get_by_id(m["user_id"]) or {}).get("email"))}
        rows = [{"user_id": uid, "email": email} for uid, email in emails.items()]
        found = person_mentions.resolve_person_mentions(text, rows, author_user_id=author_id, agent_slug=agent_slug)
        if found:
            items = chat_channel_repo().list_scope_items(channel["id"])
            allowed = {uid for uid in found if rules.readable_refusal(channel, uid, items) is None}

    def resolve(_locked_channel: dict, current: list[dict]) -> list[str]:
        still_members = {m["user_id"] for m in current}
        return [uid for uid in allowed if uid in still_members]

    return resolve


def _notify_mentioned(user: dict, channel: dict, thread: dict, stored: dict, recipients: list[str]) -> None:
    from app.notifications import clip_text, publish_notification

    sender = user.get("name") or (user.get("email") or "").split("@", 1)[0] or "Someone"
    url = f"/chat?channel={channel['id']}&channel_thread={thread['id']}"
    for recipient in recipients:
        publish_notification(
            recipient,
            {
                "kind": "channel_mention",
                "title": clip_text(f"{sender} mentioned you in a team channel", 200),
                "url": url,
                "event_key": f"channel_mention:{stored['id']}",
                "target_type": "chat_channel_thread",
                "target_id": thread["id"],
            },
        )


def _refuse_main_session_post(thread: dict, channel: dict, user: dict) -> None:
    from src.chat_channels.contributions import is_collaborative
    from src.chat_channels.member_sessions import session_threads

    if not is_collaborative(channel) or thread["id"] != channel.get("main_thread_id"):
        return
    _main, members = session_threads(channel)
    own = members.get(user["id"])
    raise _error(
        409,
        "main_session_agents_only",
        member_session_thread_id=own["id"] if own else None,
    )


def _store_message(thread_id: str, user: dict, text: str, mention_flag: bool) -> tuple[dict, dict, bool]:
    thread, channel, _member, _items = _thread_ctx(thread_id, user)
    owner_id = thread.get("member_session_user_id")
    if owner_id and owner_id != user["id"]:
        raise _error(403, "member_session_not_yours", member_user_id=owner_id)
    _refuse_main_session_post(thread, channel, user)
    agent = agents_repo().get_by_id(channel["agent_id"]) or {}
    mentions = mention_flag or _mentions(text, agent.get("slug"))

    resolve_mentions = _mention_resolver(
        "" if thread.get("member_session_user_id") else text, user["id"], agent.get("slug"), channel
    )

    def precheck(_channel: dict, _thread_row: dict, current: list[dict]) -> None:
        if all(m["user_id"] != user["id"] for m in current):
            raise _error(404, "channel_not_found")

    try:
        stored = chat_channel_repo().post_message(
            thread_id,
            author_user_id=user["id"],
            body=text,
            mentions_agent=mentions,
            resolve_mentions=resolve_mentions,
            precheck=precheck,
        )
    except pg.ThreadClosed as exc:
        raise _error(409, "thread_closed") from exc
    except pg.ChannelArchived as exc:
        raise _error(409, "channel_archived") from exc
    names = {user["id"]: user.get("name") or (user.get("email") or "").split("@", 1)[0]}
    _audit(
        user,
        "chat_channel.message_post",
        f"chat_channel:{channel['id']}",
        {
            "thread_id": thread_id,
            "message_id": stored["id"],
            "chars": len(text),
            "mention": mentions,
            "people_mentioned": len(stored["mentioned_user_ids"]),
        },
    )
    if stored["mentioned_user_ids"]:
        try:
            _notify_mentioned(user, channel, thread, stored, list(stored["mentioned_user_ids"]))
        except Exception:
            logger.warning("channel mention notification failed for message %s", stored["id"], exc_info=True)
    try:
        from src.agent_exchanges.service import fire_watches, on_person_message

        on_person_message(thread_id, stored, str(user["id"]))
        fire_watches(thread_id, stored, writer_user_id=str(user["id"]))
    except Exception:
        logger.warning("agent thread watches failed for message %s", stored["id"], exc_info=True)
    return channel, _message_view(stored, names), mentions


def _admit_mention(manager: Any, thread_id: str, user: dict, channel: dict, message: dict) -> dict:
    repo = chat_channel_repo()

    def refuse(status: int, code: str, **extra: Any) -> HTTPException:
        return _error(status, code, message=_jsonable(message), **extra)

    engine = str(getattr(manager.config, "provider", "") or "")
    if engine not in CHANNEL_ENGINE_PROVIDERS:
        raise refuse(503, "channel_engine_unsupported", provider=engine)
    if engine == "kai-agent":
        from app.api.kai import _broker_mcp_enabled

        if not _broker_mcp_enabled():
            raise refuse(503, "channel_tools_unavailable", provider=engine)
    actor_cap = _actor_cap_inputs(manager, user)

    def validate(ch: dict, _thread_row: dict, members: list[dict]):
        return rules.turn_conditions(ch, members, user["id"], repo.list_scope_items(ch["id"]))

    try:
        turn = repo.admit_turn(
            thread_id,
            actor_user_id=user["id"],
            message_id=message["id"],
            kind="mention",
            lease_seconds=channel_config.turn_lease_seconds(),
            validate=validate,
            actor_cap=actor_cap,
        )
    except pg.ActorCapReached as exc:
        raise refuse(429, "concurrency_cap", active=exc.active, cap=exc.cap) from exc
    except pg.ThreadBusy as exc:
        raise refuse(409, "channel_thread_busy", turn_id=exc.turn["id"]) from exc
    except pg.AdmissionRefused as exc:
        _audit(
            user,
            "chat_channel.turn_refused",
            f"chat_channel:{channel['id']}",
            {"thread_id": thread_id, "code": exc.code},
        )
        raise refuse(ADMISSION_STATUS.get(exc.code, 409), exc.code, **exc.detail) from exc
    _audit(
        user,
        "chat_channel.turn_start",
        f"chat_channel:{channel['id']}",
        {"thread_id": thread_id, "turn_id": turn["id"], "agent_id": channel["agent_id"]},
    )
    return turn


@router.post("/chat-channel-threads/{thread_id}/messages", response_model=ChatChannelPostedMessageOut, status_code=201)
async def post_message(thread_id: str, body: ChatChannelPostMessageBody, user: dict = Depends(_person)) -> dict:
    """Post a message as the caller. A message that @mentions the channel's agent (`@<agent-slug>`, or `mention_agent`) starts one agent turn when the caller may run the agent; the answer appears as a later message of the thread once it is finished and has been checked against the current members. The message is stored whatever happens to the turn: `409 channel_thread_busy` while the agent is answering, `403 mention_requires_agent_access` for a member who may not run the agent, `409 channel_scope_not_shared` / `channel_sealed` while the channel is blocked or sealed, `429 concurrency_cap`, `503 chat_disabled` on a process that cannot run agents. Each refusal carries the stored `message`. A member session of a Collaborative Session is written only by its member: anyone else gets `403 member_session_not_yours` with `member_user_id`, and nothing is stored. The main session of a Collaborative Session is written only by agents: a person gets `409 main_session_agents_only` with `member_session_thread_id`, their own member session to write in instead, and nothing is stored. `@<handle>` of another current member (their email's local part, or the full email when two members share it) is a person mention: it is stored on the message and notifies that member once, never starts an agent turn, and an @ that names a non-member or yourself stays plain text."""
    text = body.text.strip()
    if is_blank_message(text):
        raise _error(422, "message_empty")
    if len(text) > channel_config.message_max_chars():
        raise _error(422, "message_too_long", limit=channel_config.message_max_chars())
    channel, message, mentions = await asyncio.to_thread(_store_message, thread_id, user, text, body.mention_agent)
    if not mentions:
        return {"message": message, "turn": None}
    manager = get_current_chat_manager()
    if manager is None:
        raise _error(503, "chat_disabled", message=_jsonable(message))
    turn = await asyncio.to_thread(_admit_mention, manager, thread_id, user, channel, message)
    channel_turns.start_turn_task(manager, turn["id"])
    return {"message": message, "turn": _turn_dict(turn)}


def _jsonable(message: dict) -> dict:
    return {**message, "created_at": message["created_at"].isoformat() if message.get("created_at") else None}


def _actor_cap_inputs(manager: Any, user: dict) -> tuple[int, int]:
    from app.chat.config import concurrency_cap_for

    repo = chat_channel_repo()
    email = str(user["email"])
    cap = concurrency_cap_for(manager.config, email)
    counted = manager.cap_counted_session_ids(email)
    channel_live = sum(
        1
        for turn in repo.running_turns(actor_user_id=user["id"], alive_only=True)
        if turn.get("seat_session_id") in counted
    )
    return cap, max(len(counted) - channel_live, 0)


@router.get("/chat-channel-turns/{turn_id}", response_model=ChatChannelTurnOut)
def get_turn(turn_id: str, user: dict = Depends(_person)) -> dict:
    """One agent turn: its status (`running`, `done`, `failed`, `cancelled`, `refused`), who started it and, when it did not finish, the typed reason. Never any content."""
    turn = chat_channel_repo().get_turn(turn_id)
    if turn is None or not _turn_visible(turn, user["id"]):
        raise _error(404, "turn_not_found")
    try:
        _channel_ctx(turn["channel_id"], user, require_readable=True)
    except HTTPException as exc:
        if isinstance(exc.detail, dict) and exc.detail.get("code") == "channel_not_found":
            raise _error(404, "turn_not_found") from exc
        raise
    return _turn_dict(turn)


@router.post("/chat-channel-turns/{turn_id}/stop", response_model=ChatChannelTurnOut)
def stop_turn(turn_id: str, user: dict = Depends(_person)) -> dict:
    """Stop a running turn (the person who started it, owners and managers). Nothing it produced is published."""
    repo = chat_channel_repo()
    turn = repo.get_turn(turn_id)
    if turn is None or not _turn_visible(turn, user["id"]):
        raise _error(404, "turn_not_found")
    try:
        _channel, member, _items = _channel_ctx(turn["channel_id"], user, require_readable=False)
    except HTTPException as exc:
        if isinstance(exc.detail, dict) and exc.detail.get("code") == "channel_not_found":
            raise _error(404, "turn_not_found") from exc
        raise
    if turn["actor_user_id"] != user["id"] and member["role"] not in (pg.ROLE_OWNER, pg.ROLE_MANAGER):
        raise _error(403, "channel_role_required", required=[pg.ROLE_OWNER, pg.ROLE_MANAGER])
    ended = repo.end_turn(turn_id, attempt=None, status=pg.STATUS_CANCELLED, refusal_code="stopped")
    if ended is not None:
        channel_turns.schedule_revocation([ended])
        _audit(user, "chat_channel.turn_stop", f"chat_channel:{turn['channel_id']}", {"turn_id": turn_id})
    refreshed = repo.get_turn(turn_id)
    assert refreshed is not None
    return _turn_dict(refreshed)


@agent_router.get("/agents/{agent_slug}/allow-in-channels", response_model=ChatChannelAllowAgentOut)
def get_allow_in_channels(agent_slug: str, user: dict = Depends(_person)) -> dict:
    """Whether the agent's owner allows it to take part in Chat Channels, how many open channels it sits in, and the names of those the owner currently belongs to."""
    agent = _owned_agent(agent_slug, user)
    return _allow_view(agent["id"], user["id"], chat_channel_repo().agent_allows_channels(agent["id"]))


@agent_router.put("/agents/{agent_slug}/allow-in-channels", response_model=ChatChannelAllowAgentOut)
def put_allow_in_channels(agent_slug: str, body: ChatChannelAllowAgentBody, user: dict = Depends(_person)) -> dict:
    """Allow or stop allowing the agent in Chat Channels (the agent's owner). Allowing permits use in shared context and on members' budgets; withdrawing it cancels the agent's running channel turns at once and pauses every channel it sits in."""
    agent = _owned_agent(agent_slug, user)
    repo = chat_channel_repo()
    repo.set_agent_allows_channels(agent["id"], body.allowed)
    cancelled: list[dict] = []
    if not body.allowed:
        cancelled = repo.cancel_running_turns(agent_id=agent["id"], code="agent_not_allowed_in_channels")
        channel_turns.schedule_revocation(cancelled)
    _audit(
        user,
        "agent.allow_in_channels",
        f"agent:{agent['id']}",
        {"allowed": body.allowed, "cancelled_turns": len(cancelled)},
    )
    return _allow_view(agent["id"], user["id"], body.allowed)


def _allow_view(agent_id: str, user_id: str, allowed: bool) -> dict:
    repo = chat_channel_repo()
    return {
        "agent_id": agent_id,
        "allowed": allowed,
        "channel_count": len(repo.list_channels_for_agent(agent_id)),
        "channels": [
            {"id": c["id"], "name": c["name"]} for c in repo.list_channels_for_agent_member(agent_id, user_id)
        ],
    }


def _paused_for_rail(channel: dict, items: list[dict], states: dict[tuple[str, str], str] | None = None) -> bool:
    hit, value = _rail_paused.get(channel["id"])
    if hit:
        return value
    state = rules.evaluate_channel(channel, chat_channel_repo().list_members(channel["id"]), items, states=states)
    paused = state.status in (rules.STATUS_BLOCKED, rules.STATUS_AGENT_UNAVAILABLE)
    _rail_paused.put(channel["id"], paused)
    return paused


def _owned_agent(agent_slug: str, user: dict) -> dict:
    agent = agents_repo().get_runnable_by_slug(user["id"], agent_slug)
    if agent is None or agent.get("deleted_at") is not None:
        raise _error(404, "agent_not_found")
    if str(agent.get("owner_user_id")) != str(user["id"]):
        raise _error(403, "agent_owner_required")
    return agent


@admin_router.get("/chat-channels", response_model=ChatChannelAdminListOut)
def admin_list_channels(include_archived: bool = True, limit: int = 200, _admin: dict = Depends(require_admin)) -> dict:
    """Every channel on the instance (admins), without any of its content."""
    check_limit(limit, 1000)
    rows = chat_channel_repo().list_all_channels(include_archived=include_archived, limit=max(limit, 1))
    return {
        "source": "server",
        "data": [
            {
                "id": c["id"],
                "name": c["name"],
                "agent_id": c["agent_id"],
                "created_by_user_id": c["created_by_user_id"],
                "created_at": c["created_at"],
                "archived_at": c["archived_at"],
                "sealed_reason": c["sealed_reason"],
            }
            for c in rows
        ],
    }


@admin_router.post("/chat-channels/{channel_id}/archive", response_model=ChatChannelAdminOut)
def admin_archive_channel(channel_id: str, admin: dict = Depends(require_admin)) -> dict:
    """Archive a channel (admins): it becomes read-only and its running turn is cancelled."""
    existing = chat_channel_repo().get_channel(channel_id)
    if existing is not None:
        _end_session_artifact_access(existing)
    try:
        channel, cancelled = chat_channel_repo().archive_channel(channel_id)
    except pg.ChannelNotFound as exc:
        raise _error(404, "channel_not_found") from exc
    channel_turns.schedule_revocation(cancelled)
    _audit(admin, "chat_channel.admin_archive", f"chat_channel:{channel_id}", {"cancelled_turns": len(cancelled)})
    return {
        "id": channel["id"],
        "name": channel["name"],
        "agent_id": channel["agent_id"],
        "created_by_user_id": channel["created_by_user_id"],
        "created_at": channel["created_at"],
        "archived_at": channel["archived_at"],
        "sealed_reason": channel["sealed_reason"],
    }


@admin_router.delete("/chat-channels/{channel_id}", status_code=204)
def admin_delete_channel(channel_id: str, admin: dict = Depends(require_admin)) -> Response:
    """Erase a channel for good (admins): threads, messages, the agent's seats, turns and scope."""
    if chat_channel_repo().get_channel(channel_id) is None:
        raise _error(404, "channel_not_found")
    _erase_channel(channel_id)
    _audit(admin, "chat_channel.admin_delete", f"chat_channel:{channel_id}", {})
    return Response(status_code=204)
