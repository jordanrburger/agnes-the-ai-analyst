"""FastAPI chat REST + WebSocket endpoints."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import secrets
import time
from collections.abc import Callable, Coroutine
from concurrent.futures import Future
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Annotated, Any, Literal, NamedTuple

import duckdb
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError, model_validator
from sqlalchemy import exc as sa_exc
from starlette.types import Message
from starlette.websockets import WebSocketState

if TYPE_CHECKING:
    from app.chat.artifact_selection_images import SelectionImageStaging
    from src.repositories.chat_turns_pg import Admission

from app.api.chat_models import (
    ChatCost,
    ChatLanding,
    ChatMessage,
    ChatModelChoices,
    ChatSessionRow,
    ChatSessionsPage,
    ChatSkillsCatalog,
    ChatSuggestions,
    CreatedSession,
    FeedbackReason,
    FeedbackRecorded,
    JourneyState,
    MessagesPage,
    NextActionRecorded,
    PrepareStarted,
    SessionModelResponse,
    SessionRuntimeUnavailableError,
    StatusStreamTicket,
)
from app.api.chat_uploads import attach_uploads_to_new_chat, uploads_for_new_chat
from app.auth.access import require_chat_access
from app.auth.critical_actions import is_agent_credential, is_person_credential
from app.auth.dependencies import _get_db, refuse_driving_another_session
from app.chat import agent_run_cancel, early_admission, inbound
from app.chat.agent_conversations import (
    is_agent_thread,
    is_main_conversation,
    is_topic,
    main_conversation_runnable,
    refuse_agent_thread,
)
from app.chat.agent_display import (
    AgentDisplay,
    hidden_session_agent_ids,
    resolve_agent_display,
    unattended_session_ids,
)
from app.chat.agent_job_turns import JOB_SESSION_BUSY_MESSAGE, JobSessionBusy, TakeoverDeferred
from app.chat.answer_card import attach_card
from app.chat.artifact_companion import CompanionRefused
from app.chat.artifact_sources import (
    ARTIFACTS_WINDOW,
    ArtifactResolver,
    artifact_uses,
    attach_artifact_sources,
    conversation_artifacts,
    derivation_guard,
    read_uses,
)
from app.chat.audit import write_audit
from app.chat.cant_help import attach_cant_help
from app.chat.context_clear import ContextClearRefused, builtin_commands
from app.chat.conversation_link import conversation_url
from app.chat.document_links import attach_document_urls
from app.chat.durable_turns import ChatOwnedElsewhere, ChatTurnQuiescing, TurnSnapshot, turn_snapshot
from app.chat.durable_turns import enabled as durable_turns_enabled
from app.chat.early_admission import AdmissionInterrupted, EarlyAdmissionRefused, request_digest
from app.chat.frame_seq import stamp_frame
from app.chat.history_list import answered, curate_history, default_agent_ids, read_heads
from app.chat.manager import (
    APPROVAL_DECISIONS,
    DELIVERY_FAILED_AFTER_PERSIST_MESSAGE,
    SENDER_LIMIT_REASONS,
    ChatManager,
    ChatShuttingDown,
    ConcurrencyCapHit,
    Delivery,
    SessionNotFound,
    SessionRuntimeUnavailable,
    UserMessageClaimBusy,
    UserMessagePersistedButUndelivered,
    content_refusal,
)
from app.chat.message_parts import (
    artifact_read_uses_at_or_before,
    extend_tool_history,
    parts_to_tool_results,
    tool_history_at_or_before,
)
from app.chat.persistence import ChatRepository
from app.chat.profile_context import (
    profile_subject_id,
    profile_subject_summary,
    profile_takes_context,
    render_profile_context,
)
from app.chat.profiles import (
    ARTIFACT_COMPANION_SLUG,
    ARTIFACT_DISCUSS_SLUG,
    DATA_APP_ASK_SLUG,
    WORKFLOW_DESIGNER_SLUG,
    get_profile,
)
from app.chat.provider import SandboxCapacityError
from app.chat.record_sources import RecordClaimResolver, attach_record_sources
from app.chat.replay import GapReplayGate, replay_since
from app.chat.sandbox_runner_client import SandboxRunnerError, SandboxRunnerUnavailable
from app.chat.session_export import PERMANENT_DELETE_KILL_REASON
from app.chat.session_status import read_session_status, read_session_statuses, status_channel
from app.chat.skills_catalog import (
    BUNDLED_TEMPLATE_DIR,
    marketplace_delivery,
    merged_commands,
    merged_skills,
)
from app.chat.sources import verdict as sources_verdict
from app.chat.steering_state import history_parts as _steering_history_parts
from app.chat.turn_context import read_turn
from app.chat.types import ConversationHead, Surface
from app.chat.user_memory import chat_user_memory_available
from app.coordination.base import CoordinationUnavailable
from app.coordination.factory import coordination
from app.cursor import (
    MAX_INT4,
    check_limit,
    decode_id_cursor,
    decode_key_cursor,
    encode_id_cursor,
    encode_key_cursor,
    raise_invalid_cursor,
)
from app.resource_types import ResourceType
from app.services.chats_list import ChatsList, build_chats_list
from app.web.look import look_next
from src.audit_helpers import log_safe
from src.chat_cost import build_payload as build_chat_cost_payload
from src.chat_cost import window_since
from src.next_actions import TEXT_MAX_CHARS, extract_next_actions, normalize_suggestion
from src.observability import otel as _otel
from src.plain_text import is_plain_text
from src.product_events import emit as product_events
from src.repositories import (
    RequiresPostgresBackend,
    agents_repo,
    usage_repo,
    use_pg,
    user_journey_repo,
)
from src.repositories.agent_conversations_pg import AGENT_POST_KEY_PREFIX
from src.request_memo import request_memo_scope
from src.session_purge import PurgeReport, purge_chat_sessions
from src.sharepoint_access.scope import read_scope_for_request
from src.source_access import session_audience
from src.source_access.refusals import SourceAccessRefusal
from src.source_access.session_origin import mark_driven_by_foreign_principal, origin_for_request
from src.voice.instructions import InstructionAccessDenied, InstructionsUnavailable

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/chat", tags=["chat"])

# TEAG-126 ("submitted prompts silently disappear"): what a client sees when
# an exception between receiving its ``user_msg`` and persisting it (an
# ``InboundPublishFailed``, a DB error out of ``append_message``, a
# ``SandboxCapacityError`` at attach — anything ``reader_loop`` below does
# not already have a narrower answer for) used to unwind the WS handler and
# let uvicorn close the socket with no explanation. Fixed copy only — never
# the exception text, per the security playbook's "no internals to the
# client" rule; the traceback goes to the server log instead.
_DELIVERY_FAILED_MESSAGE = "Your message could not be delivered. Please try again."


def chat_is_available(app: Any) -> bool:
    """Whether a chat session could be started on this instance right now.

    "Enabled" is not "running": startup can leave ``chat_config.enabled``
    true while ``chat_manager`` is None after a provider/secret/runtime
    failure, and every chat call then answers 503 ``chat_disabled``
    (:func:`_get_manager`). But the manager is only expected in a process
    holding the gateway role: in a role-split deployment the api replicas
    serve pages (and the artifact reader host) while the proxy sends
    ``/api/chat/*`` to the gateway, so an absent local manager there means
    "chat lives elsewhere", not "chat is down"."""
    from app.roles import Role, role_enabled

    cfg = getattr(app.state, "chat_config", None)
    if not (cfg and cfg.enabled):
        return False
    return getattr(app.state, "chat_manager", None) is not None or not role_enabled(Role.GATEWAY)


def user_may_start_chat(app: Any, user: Any) -> bool:
    """Whether ``user`` could create a chat session: chat is available
    (:func:`chat_is_available`) and they pass the SAME resource check
    :data:`require_chat_access` gates every chat route on (``can_access`` on
    the ``chat`` singleton — god-mode included). A restricted principal is
    refused a session outright (:func:`_reject_restricted_principal`), so it
    never qualifies. For surfaces that offer a way INTO chat (the artifact
    reader's "Discuss in Agnes") and must not offer a dead end."""
    from app.auth.session_principal import PRINCIPAL_TYPES

    if isinstance(user, PRINCIPAL_TYPES) or not isinstance(user, dict) or not user.get("id"):
        return False
    if not chat_is_available(app):
        return False
    # `has_resource_access` is the SAME "check, resync stale Google groups on
    # a miss, check again" retry `require_chat_access` runs on every other
    # chat route — reused rather than duplicated with a bare `can_access`
    # call. The resync itself is throttled (one attempt per user per 60s,
    # app.auth.access._RESYNC_COOLDOWN_SECONDS) and a no-op unless Google
    # Workspace sync is configured, so calling it from a page render (this
    # helper backs the reader menu's "Discuss in Agnes" link) does not add
    # an unthrottled external call — worst case one Admin SDK request per
    # reader per minute, not per render.
    from app.auth.access import has_resource_access

    return has_resource_access(user, ResourceType.CHAT, "chat")


def _hide_restricted_principal(user: object) -> None:
    from app.auth.session_principal import PRINCIPAL_TYPES

    if isinstance(user, PRINCIPAL_TYPES):
        raise HTTPException(404)


def _reject_restricted_principal(user: object, what: str) -> None:
    """403 a co-session / agent-session caller before the handler subscripts ``user``.

    ``require_resource_access`` returns whatever principal it authorized, and for
    a restricted principal that is a FROZEN DATACLASS
    (``SessionPrincipal`` / ``AgentPrincipal``), not a dict — see
    ``app/auth/access.py`` where the two branches diverge. So ``user["email"]``
    raises ``TypeError: 'SessionPrincipal' object is not subscriptable`` and the
    caller gets a 500 where it should get a 403.

    Semantically these operations have no restricted-principal meaning anyway: a
    co-session has no single identity to own a conversation or an onboarding
    journey, and an agent-session must not mutate its owner's. ``app/api/stack.py``
    added the identical guard for the identical hazard in this same change
    (``_reject_co_session``) — this is that guard for the chat routes, which were
    missed (review of #1104).
    """
    from app.auth.session_principal import PRINCIPAL_TYPES

    if isinstance(user, PRINCIPAL_TYPES):
        raise HTTPException(403, f"co_session cannot {what}")


# WS auth tickets ride the coordination backend (single-use KV with TTL) —
# not a module-level dict. In single-process ``memory`` mode that's still
# just an in-process dict under the hood (see app.coordination.memory), so
# behavior is unchanged from the original in-memory store; configuring the
# ``redis`` backend makes tickets visible across replicas, which is what HA
# deployments need (see app/startup_guards.py for the multi-process gate).
_TICKET_TTL_SEC = 60
_TICKET_KEY_PREFIX = "ws-ticket:"


class SessionTicket(NamedTuple):
    chat_id: str
    user_email: str
    by_person: bool
    by_agent: bool


def _issue_ticket(chat_id: str, user_email: str, *, by_person: bool = False, by_agent: bool = False) -> str:
    ticket = secrets.token_urlsafe(32)
    payload = json.dumps({"chat_id": chat_id, "user_email": user_email, "by_person": by_person, "by_agent": by_agent})
    coordination().kv_set(f"{_TICKET_KEY_PREFIX}{ticket}", payload, ttl_s=_TICKET_TTL_SEC)
    return ticket


def _issue_ticket_for(request: Request, chat_id: str, user: Any) -> str:
    return _issue_ticket(
        chat_id,
        user["email"],
        by_person=is_person_credential(request, user),
        by_agent=is_agent_credential(request, user),
    )


def _consume_session_ticket(ticket: str) -> SessionTicket | None:
    raw = coordination().kv_delete(f"{_TICKET_KEY_PREFIX}{ticket}")
    if raw is None:
        return None
    try:
        rec = json.loads(raw)
        by_person = rec.get("by_person") is True
        return SessionTicket(
            rec["chat_id"], rec["user_email"], by_person, rec.get("by_agent", not by_person) is not False
        )
    except (ValueError, KeyError, TypeError):
        return None


def _consume_ticket(ticket: str) -> tuple[str, str] | None:
    consumed = _consume_session_ticket(ticket)
    return None if consumed is None else (consumed[0], consumed[1])


# The per-USER status stream's tickets. Same TTL and same one-shot consume
# as the per-session ones above, under a DIFFERENT key prefix on purpose: a
# ticket minted for one socket must never open the other, and the two
# payloads are not interchangeable (a session ticket names a conversation,
# this one names the owner whose channel is about to be subscribed to).
_STATUS_TICKET_KEY_PREFIX = "ws-status-ticket:"


def _issue_status_ticket(user_email: str) -> str:
    ticket = secrets.token_urlsafe(32)
    payload = json.dumps({"user_email": user_email})
    coordination().kv_set(f"{_STATUS_TICKET_KEY_PREFIX}{ticket}", payload, ttl_s=_TICKET_TTL_SEC)
    return ticket


def _consume_status_ticket(ticket: str) -> str | None:
    raw = coordination().kv_delete(f"{_STATUS_TICKET_KEY_PREFIX}{ticket}")
    if raw is None:
        return None
    try:
        return json.loads(raw)["user_email"]
    except (ValueError, KeyError, TypeError):
        return None


class PreviewSkill(BaseModel):
    """A draft skill to make invokable for one session. Both fields are
    untrusted; see the note on CreateSessionBody.preview_skill."""

    name: str = Field(default="", max_length=120)
    body: str = Field(default="", max_length=40_000)


class ActionPreviewRef(BaseModel):
    artifact: str = Field(min_length=1, max_length=200)
    action: str = Field(min_length=1, max_length=64)
    preview: str = Field(min_length=1, max_length=100)


class CreateSessionBody(BaseModel):
    surface: str = "web"
    title: str | None = None
    # Optional authoring-agent profile (see app/chat/profiles.py). Spawn-time
    # only — shapes the session persona + knowledge skill; not persisted.
    profile: str | None = None
    #: Per-session context for a profile that takes one (today: the agent
    #: builder — the agent being edited and its unsaved draft). Rendered in
    #: the route, under the caller's identity, into the Markdown the manager
    #: appends to the profile's CLAUDE.md at spawn; see
    #: app/chat/profile_context.py. Refused for a profile that takes none.
    #: For ``artifact-discuss``, ``{"artifact_id": <ref>, "ask": true}`` opts
    #: into a conversation BOUND to the artifact's chat settings (its pinned
    #: agent's instructions, closed when chat is turned off or the pin
    #: changes — app/chat/artifact_chat.py); ``{"artifact_id": <ref>}``
    #: alone keeps the unbound Discuss conversation.
    profile_context: dict[str, Any] | None = None
    #: Run one of the caller's OWN named agents in this session instead of
    #: their default. The runtime for this already existed and is surface-
    #: agnostic (``ChatManager.create_session(agent_id=...)``, the same seam
    #: ``POST /api/v1/agents/{slug}/sessions`` uses); web chat was simply never
    #: wired to it, which is why agents could be configured but not used.
    agent_slug: str | None = None
    memory_off: bool = False
    model: str | None = Field(default=None, max_length=128)
    attach_upload_ids: list[str] = Field(default_factory=list, max_length=8)
    #: A draft SKILL to make invokable in this session only — what backs the
    #: /skills builder's Preview. The skills catalog reports what is on disk
    #: in the session's project scope, so previewing a skill that exists
    #: nowhere but the author's browser means writing it into that scope.
    #:
    #: Untrusted on both fields. The name becomes a DIRECTORY name and is
    #: replaced rather than sanitized (WorkdirManager.safe_skill_dirname); the
    #: body is capped here and again at the write. The write is contained to
    #: the session's own `.claude`, which is forced to a copy so a draft can
    #: never reach the author's shared workspace — see
    #: tests/test_preview_skill_containment.py.
    #:
    #: Nothing is persisted: it lives in memory for the life of the session,
    #: because a preview that outlived the tab would be a copy of unfinished
    #: work nobody asked us to keep.
    preview_skill: PreviewSkill | None = None
    action_preview: ActionPreviewRef | None = Field(
        default=None,
        description="Open an ordinary chat with the agent a report action names, for a preview you prepared. The "
        "server revalidates the preview and derives the agent; the task is never sent as a message and is not "
        "part of the session's context. Refused together with profile, profile_context, agent_slug or "
        "preview_skill.",
    )


def _get_manager(request: Request) -> ChatManager:
    mgr = getattr(request.app.state, "chat_manager", None)
    if mgr is None:
        raise HTTPException(
            status_code=503,
            detail={"kind": "chat_disabled", "hint": "Operator must enable chat.enabled in instance.yaml"},
        )
    return mgr


def _hidden_agent_threads() -> tuple[str, ...]:
    from app.chat.agent_conversations import conversations_enabled

    return ("main", "topic") if conversations_enabled() else ("topic",)


def _get_repo(request: Request) -> ChatRepository:
    return request.app.state.chat_repo


def _default_agent_id(owner_user_id: str) -> str:
    """Resolve the caller's default agent id, attributing every web session
    to it (behavior otherwise unchanged — same profile, same rails).

    ``get_or_create_default`` is SELECT-then-INSERT with no transaction
    spanning both statements, so two concurrent first-touch requests for the
    same user can both miss the SELECT and race the INSERT; the loser hits
    the unique constraint on the default-agent row. Retry once — the winner's
    row now exists, so the retried SELECT finds it.
    """
    try:
        return agents_repo().get_or_create_default(owner_user_id)["id"]
    except (duckdb.ConstraintException, sa_exc.IntegrityError):
        return agents_repo().get_or_create_default(owner_user_id)["id"]


def _routed_ask_agent(context: dict[str, Any], user: dict[str, Any]) -> str | None:
    from app.api.data_apps import _get_row_or_404
    from app.chat.ask_agent_router import route_ask_agent
    from app.chat.profile_context import _DataAppAskContext

    ctx = _DataAppAskContext(**context)
    if not ctx.question:
        return None
    row = _get_row_or_404(ctx.data_app_slug, user=user)
    return route_ask_agent(user, row, ctx.question)


def _resolve_agent_id(agent_slug: str | None, user: dict) -> str:
    """Which agent this session runs as — a named one, else the default.

    Access is checked here rather than left to the broker: an agent is a
    scoped identity, so naming one this caller neither owns nor was shared
    (C2.3, `ResourceType.AGENT` grant) would hand them a persona built on
    grants that are not theirs. 404 for "no such slug/id", "not yours", and
    "not shared with you" alike, so the endpoint does not confirm the
    existence of another user's private agent.

    Scope enforcement itself is NOT re-implemented — the returned id goes
    through the same ``_load_agent_row``/broker seam as the agent-as-API route,
    so a ``'selected'``-scoped agent is restricted identically whichever door
    the session came in through. ``tests/test_agent_scope_e2e.py`` pins that.
    """
    if not agent_slug:
        return _default_agent_id(user["id"])
    # `get_runnable_by_slug` resolves `agent_slug` first in the caller's own
    # slug namespace (owned), else as the target agent's id (shared via a
    # grant) — see its docstring for why slug alone cannot address someone
    # else's agent. Either way a non-owner/non-grantee gets no row back —
    # there is no window where a foreign row is fetched and then rejected.
    row = agents_repo().get_runnable_by_slug(user["id"], agent_slug)
    if not row:
        raise HTTPException(status_code=404, detail={"kind": "agent_not_found", "hint": agent_slug})
    from app.auth.run_identity import agent_run_block

    block = agent_run_block(row, user["id"])
    if block:
        raise HTTPException(status_code=403, detail={"kind": block, "hint": agent_slug})
    return str(row["id"])


def _concurrency_cap_http(exc: ConcurrencyCapHit) -> HTTPException:
    """The 429 a session creation answers at the per-user cap. STRUCTURED,
    not just the sentence. `hint` reads "user <email> has 3 active sessions;
    cap = 3" — a line with somebody's address in it, written for a log — so
    the client could not show it and showed nothing instead: the refusal
    reached the browser console and never the screen (#2593). The numbers
    and the ids ride separately so the landing can say "3 of 3" and name
    the conversations holding the slots, which is the whole of what the
    reader has to act on."""
    return HTTPException(
        status_code=429,
        detail={
            "kind": "concurrency_cap",
            "hint": str(exc),
            "open": exc.active,
            "cap": exc.cap,
            # The caller's OWN live sessions — the same rows their rail is
            # already showing. Names, not ids, would be the server writing
            # copy; the client has the titles and renders them with
            # textContent.
            "sessions": list(exc.session_ids),
        },
    )


def _artifact_chat_binding_for_create(body: CreateSessionBody, user: dict):
    """What an artifact-bound Discuss conversation (``profile=artifact-
    discuss`` with ``profile_context: {artifact_id, ask: true}``) is created
    with — or the refusal. The companion's rules (#2983):

    - ``agent_slug`` is refused (400): the conversation runs as the reader's
      own default agent; the artifact's pin reaches it as instructions only.
    - Only the interactive web surface (400): every write in an artifact
      conversation goes to a human's approval card.
    - The context is exactly ``{artifact_id, ask: true}`` (400
      ``profile_context_invalid`` for anything else — a client-sent
      ``agent_id`` or ``version`` included). The pin and its fingerprint are
      derived server-side from one artifact snapshot and validated by the
      ONE validator every turn runs (404 unreadable → 409 chat off / pin
      gone). Off the event loop: synchronous artifact + agent reads.
    """
    from app.chat.artifact_chat import resolve_for_discuss_creation

    if body.agent_slug:
        raise HTTPException(
            status_code=400,
            detail={
                "kind": "companion_agent_slug_unsupported",
                "hint": "an artifact conversation runs as your default agent",
            },
        )
    if body.surface != Surface.WEB.value:
        raise HTTPException(
            status_code=400,
            detail={"kind": "companion_surface_unsupported", "hint": body.surface},
        )
    try:
        return resolve_for_discuss_creation(body.profile_context or {}, user)
    except ValidationError as exc:
        first = exc.errors()[0] if exc.errors() else {}
        raise HTTPException(
            status_code=400,
            detail={"kind": "profile_context_invalid", "hint": str(first.get("msg", ""))[:200]},
        ) from exc
    except CompanionRefused as refused:
        raise refused.http() from refused


def _action_preview_for_create(ref: ActionPreviewRef, user: dict, request: Request) -> dict[str, Any]:
    from app.artifacts.access import at_least, effective_level, resolve_agent_artifact
    from app.auth.human_witnessed import deny_non_human
    from app.instance_config import artifacts_config
    from src.artifacts import action_runs
    from src.artifacts.errors import ArtifactError

    deny_non_human(user, request, what="Opening a report action in chat is")
    if not artifacts_config().get("enabled"):
        raise HTTPException(status_code=404, detail={"error": "artifact_not_found"})
    pub = resolve_agent_artifact(ref.artifact)
    level = effective_level(user, pub) if pub else None
    if pub is None or level is None or not at_least(level, "read"):
        raise HTTPException(status_code=404, detail={"error": "artifact_not_found"})
    try:
        return action_runs.load_preview(pub, user, ref.action, ref.preview, request)
    except ArtifactError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.as_dict()) from exc


def _run_start_toolset(session: Any, user: dict) -> dict[str, Any] | None:
    from app.chat.toolset_snapshot import snapshot_for_chat
    from src.agent_tool_preflight import failed_snapshot
    from src.repositories import agents_repo

    if not session.agent_id:
        return None
    try:
        agent = agents_repo().get_by_id(session.agent_id)
    except Exception:
        logger.warning("tool snapshot: could not read agent %s", session.agent_id, exc_info=True)
        return failed_snapshot()
    if not agent:
        return None
    return snapshot_for_chat(session.id, agent, user["id"], session.surface)


@router.post("/sessions", status_code=201, response_model=CreatedSession, response_model_exclude_unset=True)
async def create_session(
    body: CreateSessionBody,
    request: Request,
    user: dict = Depends(require_chat_access),
):
    # Before anything subscripts `user`. A restricted principal reaches this
    # route as a frozen dataclass, so `user["id"]` in _resolve_agent_id below
    # would raise TypeError and return 500 where 403 is the answer. The hazard
    # predates `agent_slug`, but that field is what makes the semantics matter:
    # an agent session naming another of its owner's agents would be picking up
    # a persona built on grants it was not given.
    _reject_restricted_principal(user, "start a conversation")
    title = _validated_title(body.title) if body.title and body.title.strip() else None
    mgr = _get_manager(request)
    if body.profile is not None and get_profile(body.profile) is None:
        raise HTTPException(
            status_code=400,
            detail={"kind": "unknown_profile", "hint": body.profile},
        )
    if body.profile == DATA_APP_ASK_SLUG:
        from app.instance_config import get_agent_data_app_access_enabled

        if not get_agent_data_app_access_enabled():
            raise HTTPException(
                status_code=404,
                detail={"kind": "data_app_ask_disabled", "hint": "agent_data_app_access is off"},
            )
    if body.profile == ARTIFACT_COMPANION_SLUG:
        raise HTTPException(
            status_code=410,
            detail={
                "kind": "profile_retired",
                "hint": "use profile artifact-discuss with profile_context {artifact_id, ask: true}",
            },
        )
    if body.profile == WORKFLOW_DESIGNER_SLUG and not body.profile_context:
        raise HTTPException(
            status_code=400,
            detail={"kind": "profile_context_invalid", "hint": "the workflow designer needs {artifact_id}"},
        )
    context_text: str | None = None
    bound = None
    from app.chat.artifact_chat import is_bound_discuss_request

    if body.profile == ARTIFACT_DISCUSS_SLUG and is_bound_discuss_request(body.profile_context):
        # The opt-in (`ask: true`): bound to the artifact's chat settings,
        # stored as the row's binding, never as rendered text.
        bound = await asyncio.to_thread(_artifact_chat_binding_for_create, body, user)
    elif body.profile_context is not None:
        if body.profile is None or not profile_takes_context(body.profile):
            raise HTTPException(
                status_code=400,
                detail={"kind": "profile_context_unexpected", "hint": body.profile or ""},
            )
        try:
            # Rendered HERE, as the caller: the renderer's own access check
            # (the agent builder 404s a non-owner) runs before a session
            # exists, so a refused context never leaves a session behind.
            context_text = render_profile_context(body.profile, body.profile_context, user)
        except ValidationError as exc:
            first = exc.errors()[0] if exc.errors() else {}
            raise HTTPException(
                status_code=400,
                detail={"kind": "profile_context_invalid", "hint": str(first.get("msg", ""))[:200]},
            ) from exc
    agent_slug = body.agent_slug
    action_run: dict[str, Any] | None = None
    if body.action_preview is not None:
        if (
            body.profile is not None
            or body.profile_context is not None
            or body.agent_slug
            or body.preview_skill is not None
            or body.surface != Surface.WEB.value
        ):
            raise HTTPException(
                status_code=400,
                detail={
                    "kind": "action_preview_conflict",
                    "hint": "an action preview opens an ordinary web chat and takes no profile, agent or skill preview",
                },
            )
        action_run = await asyncio.to_thread(_action_preview_for_create, body.action_preview, user, request)
        agent_slug = str(action_run["agent_id"])
    if body.profile == DATA_APP_ASK_SLUG and not agent_slug and body.profile_context:
        agent_slug = await asyncio.to_thread(_routed_ask_agent, body.profile_context, user)
    agent_id = _resolve_agent_id(agent_slug, user)
    wanted = body.model.strip() if body.model else ""
    chosen = (
        await asyncio.to_thread(_checked_model_choice, wanted, agent_id=agent_id, surface=body.surface)
        if wanted
        else None
    )
    carried = uploads_for_new_chat(user, body.attach_upload_ids)
    try:
        s = await mgr.create_session(
            user_email=user["email"],
            surface=Surface(body.surface),
            title=title,
            profile=body.profile,
            profile_subject_id=profile_subject_id(body.profile or "", body.profile_context),
            agent_id=agent_id,
            preview_skill=body.preview_skill.model_dump() if body.preview_skill else None,
            profile_context=context_text,
            profile_context_json=bound.binding.as_dict() if bound is not None else None,
            origin=await asyncio.to_thread(origin_for_request, request, user),
            memory_off=bool(body.memory_off) and chat_user_memory_available(),
        )
    except ConcurrencyCapHit as exc:
        raise _concurrency_cap_http(exc) from exc
    except InstructionAccessDenied as exc:
        raise HTTPException(status_code=403, detail={"kind": exc.code, "hint": str(exc)}) from exc
    except InstructionsUnavailable as exc:
        raise HTTPException(status_code=503, detail={"kind": exc.code, "hint": exc.message}) from exc
    if chosen is not None:
        await asyncio.to_thread(_get_repo(request).set_model, s.id, chosen)
    attached = attach_uploads_to_new_chat(user["email"], carried, s.id) if carried else []
    ticket = _issue_ticket_for(request, s.id, user)
    audit_params: dict[str, Any] = {"surface": body.surface}
    if chosen is not None:
        audit_params["model"] = chosen
    if action_run is not None:
        audit_params.update(
            {
                "artifact_id": action_run["artifact_id"],
                "version": action_run["version_number"],
                "action_id": action_run["action_id"],
                "preview_id": action_run["id"],
            }
        )
        try:
            from src.artifacts import action_runs

            await asyncio.to_thread(action_runs.bind_preview_session, action_run["id"], s.id)
        except Exception:
            logger.warning("action preview %s: could not record session %s", action_run["id"], s.id, exc_info=True)
    if body.profile:
        # A companion (or any profiled) row tells itself apart from a plain
        # chat in the audit trail — the slug, never the context.
        audit_params["profile"] = body.profile
    log_safe(
        user_id=user["id"],
        action="chat.session.create",
        resource=f"session:{s.id}",
        params=audit_params,
    )
    # What the conversation is ABOUT, for the chat's "Discussing: <title>
    # (vN)" line — resolved here, as the caller, under the same rule the
    # profile context was (`profile_subject_summary`). None for any session
    # with no subject to show. Off the event loop: the lookup does a
    # synchronous artifact read + grant check.
    subject = await asyncio.to_thread(
        profile_subject_summary,
        body.profile,
        profile_subject_id(body.profile or "", body.profile_context),
        user,
    )
    # From the request, not the row: the frozen DuckDB backend drops the
    # `profile` marker, and whether the conversation is bound is decided
    # here, by what was just stored.
    from app.chat.artifact_chat import is_artifact_profile

    artifact_chat = {"bound": bound is not None} if is_artifact_profile(body.profile) else None
    toolset = None if bound is not None else await asyncio.to_thread(_run_start_toolset, s, user)
    return {
        **(toolset or {}),
        "id": s.id,
        "surface": s.surface.value,
        "title": s.title,
        # Which agent this session runs AS. Always set (an unnamed web session
        # is attributed to the caller's default agent, see _resolve_agent_id),
        # so a client tells "named agent" from "default" by comparing against
        # the `is_default` row in GET /api/v1/agents rather than by null-checking.
        # The composer's agent picker needs this to label a session it did not
        # itself create.
        "agent_id": s.agent_id,
        "memory_off": bool(getattr(s, "memory_off", False) or False),
        "attached_upload_ids": attached,
        "subject": subject,
        **({"artifact_chat": artifact_chat} if artifact_chat is not None else {}),
        "ws_ticket": ticket,
        "ws_url": f"/api/chat/sessions/{s.id}/stream?ticket={ticket}",
    }


def _conversation_agent(agent_ref: str, user: dict) -> dict:
    _reject_restricted_principal(user, "open an agent conversation")
    row = agents_repo().get_by_id(_resolve_agent_id(agent_ref, user)) or {}
    if row.get("is_default"):
        raise HTTPException(status_code=400, detail={"error": "default_agent_has_chats", "hint": agent_ref})
    return row


def _plain_web_conversations(listed: list[Any]) -> list[Any]:
    rows = [
        s
        for s in listed
        if s.surface == Surface.WEB
        and not s.profile
        and not s.is_co_session
        and not s.delegated_from
        and not is_topic(s)
    ]
    unattended = unattended_session_ids(s.id for s in rows)
    return [s for s in rows if s.id not in unattended]


def _conversation_sessions(repo: Any, user: dict, agent_id: str) -> list[Any]:
    from app.chat.agent_conversations import conversations_enabled

    listed = repo.list_agent_sessions(user["email"], agent_id)
    if conversations_enabled():
        return [s for s in listed if is_main_conversation(s) and not s.archived]
    return _plain_web_conversations(listed)


def _earlier_web_conversations(repo: Any, user: dict, agent_id: str) -> list[Any]:
    from app.chat.agent_conversations import conversations_enabled

    if not conversations_enabled():
        return []
    listed = [s for s in repo.list_agent_sessions(user["email"], agent_id) if not is_agent_thread(s)]
    return [s for s in _plain_web_conversations(listed) if s.message_count and not s.archived]


def _app_ask_conversations(repo: Any, user: dict, agent_id: str) -> list[Any]:
    asked = [
        s
        for s in repo.list_agent_sessions(user["email"], agent_id)
        if s.profile == DATA_APP_ASK_SLUG and s.message_count and not s.archived and s.surface == Surface.WEB
    ]
    for s in asked:
        app_slug = getattr(s, "profile_subject_id", None)
        if app_slug:
            s.title = f"{s.title or 'Question'} · asked in {app_slug}"
    return asked


def _live_conversation(rows: list[Any]) -> Any | None:
    live = [s for s in rows if not s.archived]
    return next((s for s in live if s.message_count), live[0] if live else None)


async def _conversation_payload(s: Any, user: dict) -> dict:
    toolset = await asyncio.to_thread(_run_start_toolset, s, user)
    return {
        **(toolset or {}),
        "id": s.id,
        "surface": s.surface.value,
        "title": s.title,
        "agent_id": s.agent_id,
        "memory_off": bool(getattr(s, "memory_off", False) or False),
        "attached_upload_ids": [],
        "subject": None,
    }


def _agent_conversations(agent_ref: str, request: Request, user: dict) -> tuple[dict, Any, list[Any]]:
    agent = _conversation_agent(agent_ref, user)
    repo = _get_repo(request)
    return agent, repo, _conversation_sessions(repo, user, str(agent["id"]))


def _conversation_items(rows: list[Any], live_id: str | None) -> list[dict]:
    return [
        {
            "id": s.id,
            "title": s.title,
            "started_at": s.started_at,
            "last_message_at": s.last_message_at,
            "message_count": s.message_count,
            "archived": s.archived,
            "live": s.id == live_id,
        }
        for s in rows
        if s.message_count or s.id == live_id
    ]


class ConversationSession(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    surface: str
    title: str | None = None
    agent_id: str | None = None
    memory_off: bool
    attached_upload_ids: list[str]
    subject: dict[str, Any] | None = None


class ConversationResponse(BaseModel):
    session: ConversationSession


class ConversationListItem(BaseModel):
    id: str
    title: str | None = None
    started_at: datetime | None = None
    last_message_at: datetime | None = None
    message_count: int
    archived: bool
    live: bool


class ConversationListResponse(BaseModel):
    live_session_id: str | None = None
    items: list[ConversationListItem]


class RunCardFile(BaseModel):
    name: str
    url: str
    kind: str


class RunCardFix(BaseModel):
    label: str
    href: str | None = None


class RunCardError(BaseModel):
    text: str | None = None
    code: str | None = None
    cause: str | None = None
    raw: str | None = None
    fix: RunCardFix | None = None


class RunCardTask(BaseModel):
    task_id: str
    state: str
    subject_label: str
    topic_id: str
    topic_title: str | None = None
    outcome: str | None = None


class RunCardBackgroundUpdate(BaseModel):
    update_id: str
    run_id: str
    state: Literal["requested", "delivered", "rejected", "unconfirmed"]
    phase: Literal["queued", "initial", "running"]
    reason: (
        Literal[
            "too_late", "owner_changed", "delivery_unconfirmed", "unavailable", "outcome_not_recorded", "update_stopped"
        ]
        | None
    ) = None
    child_turn_id: str | None = None


class RunCard(BaseModel):
    run_id: str
    schedule_id: str | None = None
    schedule_name: str | None = None
    run_now: bool
    status: str
    live: bool
    report_kind: str | None = None
    end_reason: str | None = None
    headline: str | None = None
    summary: str | None = None
    body: str | None = None
    started_at: str | None = None
    finished_at: str | None = None
    moment: str | None = None
    error: RunCardError | None = None
    superseded_by_run_id: str | None = None
    files: list[RunCardFile]
    session_id: str | None = None
    can_cancel: bool = False
    cancel_requested: bool = False
    task: RunCardTask | None = None
    background_updates: list[RunCardBackgroundUpdate] = Field(default_factory=list)


class RunCardListResponse(BaseModel):
    items: list[RunCard]
    live: bool


class RunConversationResponse(BaseModel):
    session_id: str
    live: bool


@router.get("/agents/{agent_ref}/conversation", response_model=ConversationResponse)
async def get_agent_conversation(
    agent_ref: str,
    request: Request,
    user: dict = Depends(require_chat_access),
):
    """The caller's one ongoing conversation with a named agent. Never creates one:
    `404 conversation_not_found` until the first message starts it."""
    _agent, _repo, rows = await asyncio.to_thread(_agent_conversations, agent_ref, request, user)
    live = _live_conversation(rows)
    if live is None:
        raise HTTPException(status_code=404, detail={"code": "conversation_not_found"})
    return {"session": await _conversation_payload(live, user)}


@router.get("/agents/{agent_ref}/conversations", response_model=ConversationListResponse)
async def list_agent_conversations(
    agent_ref: str,
    request: Request,
    user: dict = Depends(require_chat_access),
):
    _reject_restricted_principal(user, "list agent conversations")
    agent, repo, rows = await asyncio.to_thread(_agent_conversations, agent_ref, request, user)
    live = _live_conversation(rows)
    live_id = live.id if live is not None else None
    earlier = await asyncio.to_thread(_earlier_web_conversations, repo, user, str(agent["id"]))
    asked = await asyncio.to_thread(_app_ask_conversations, repo, user, str(agent["id"]))
    return {"live_session_id": live_id, "items": _conversation_items([*rows, *earlier, *asked], live_id)}


def _owned_agent_runs(agent: dict, user: dict) -> bool:
    return str(agent.get("owner_user_id") or "") == str(user.get("id") or "")


def _default_background_agent(agent_ref: str, user: dict) -> dict | None:
    from src.repositories import use_pg

    if not use_pg():
        return None
    _reject_restricted_principal(user, "read background runs")
    agent = agents_repo().get_by_id(_resolve_agent_id(agent_ref, user)) or {}
    return agent if agent.get("is_default") and _owned_agent_runs(agent, user) else None


def _default_background_run(agent_ref: str, run_id: str, user: dict) -> tuple[dict, dict, dict] | None:
    from app.chat.copilot_background_runs import owned_binding

    agent = _default_background_agent(agent_ref, user)
    if agent is None:
        return None
    background = owned_binding(run_id, agent, user)
    if background is None:
        return None
    return agent, _owned_schedule_run(agent, run_id, user), background


RUN_CARD_DETAIL_LIMIT = 30


def _owned_schedule_run(agent: dict, run_id: str, user: dict) -> dict:
    from src.repositories import agent_runs_repo

    run = agent_runs_repo().get(run_id)
    from app.chat.copilot_background_runs import owned_binding

    if (
        run is not None
        and run.get("agent_id") == agent["id"]
        and run.get("owner_user_id") == user["id"]
        and owned_binding(run_id, agent, user) is not None
    ):
        return run
    if (
        run is None
        or run["agent_id"] != agent["id"]
        or run["trigger_kind"] != "schedule"
        or run.get("owner_user_id") != user["id"]
        or not _owned_agent_runs(agent, user)
    ):
        raise HTTPException(status_code=404, detail={"code": "run_not_found"})
    return run


def _run_task_links(run_ids: list[str]) -> dict[str, dict]:
    from src.repositories import agent_tasks_repo, use_pg

    if not use_pg():
        return {}
    try:
        return agent_tasks_repo().links_for_runs(run_ids)
    except Exception:
        logger.exception("run cards: reading task links failed")
        return {}


def _with_task_waits(rows: list[dict]) -> list[dict]:
    from src.agent_runs import TASK_STILL_WAITING, yielded_to_wait
    from src.repositories import agent_tasks_repo

    waited = [str(row["id"]) for row in rows if yielded_to_wait(row)]
    if not waited:
        return rows
    try:
        waiting = agent_tasks_repo().still_waiting_runs(waited)
    except Exception:
        logger.warning("run cards: could not read which waiting tasks still wait", exc_info=True)
        return rows
    return [{**row, TASK_STILL_WAITING: str(row["id"]) in waiting} if str(row["id"]) in waited else row for row in rows]


def _agent_run_cards(
    agent: dict, rows: list[dict], user: dict, *, detail_limit: int = RUN_CARD_DETAIL_LIMIT
) -> list[dict]:
    from app.api.chat_session_files import _harvested_entries
    from app.chat import agent_run_cards
    from app.services.agent_activity import agent_connection_issues
    from app.services.per_user_connections import connection_statuses
    from src.agent_runs import cleared_by, run_report
    from src.repositories import agent_runs_repo, agent_schedules_repo

    names: dict[str, str | None] = {}
    schedules = agent_schedules_repo()
    runs = agent_runs_repo()
    detailed: set[str] = set()
    for row in sorted(rows, key=agent_run_cards.run_moment, reverse=True):
        if len(detailed) == detail_limit:
            break
        if row["status"] in ("succeeded", "needs_attention") and row.get("session_id") and run_report(row)[0] != "none":
            detailed.add(row["id"])
    first_success: dict[str, list[dict]] = {}
    for row in sorted(rows, key=lambda r: (r["started_at"], r["id"])):
        if row["status"] == "succeeded" and row.get("report_kind") != "question" and row.get("trigger_ref"):
            first_success.setdefault(row["trigger_ref"], []).append(row)
    issue: list[Any] = []

    def connection_issue() -> dict | None:
        if not issue:
            try:
                found = agent_connection_issues(str(agent["id"]), connection_statuses(user))
            except Exception:
                logger.exception("run cards: reading per-user connections failed")
                found = []
            issue.append(found[0] if found else None)
        return issue[0]

    from app.chat.copilot_background_runs import update_receipts_for_runs

    cancel_enabled = agent_run_cancel.enabled()
    background_updates = update_receipts_for_runs([row["id"] for row in rows], agent["id"], user["email"])
    task_links = _run_task_links([row["id"] for row in rows])
    items: list[dict] = []
    for row in _with_task_waits(rows):
        ref = row.get("trigger_ref")
        if ref and ref not in names:
            schedule = schedules.get(ref)
            names[ref] = schedule["name"] if schedule and schedule.get("agent_id") == agent["id"] else None
        superseded = None
        if row["status"] == "failed" and cleared_by(row) == "later_success" and ref:
            later = next((s for s in first_success.get(ref, []) if s["started_at"] > row["started_at"]), None)
            superseded = later["id"] if later else runs.next_success_id(ref, row["started_at"])
        files: list[dict[str, str]] = []
        body = None
        if row["id"] in detailed:
            files = agent_run_cards.run_files(row["session_id"], _harvested_entries(row["session_id"]))
            body = agent_run_cards.run_body(row["session_id"], row.get("turn_id"))
        items.append(
            agent_run_cards.card_item(
                row,
                schedule_name=names.get(ref) if ref else None,
                files=files,
                superseded_by=superseded,
                body=body,
                connection_issue=connection_issue,
                task=task_links.get(row["id"]),
            )
        )
        may_cancel = cancel_enabled
        if not may_cancel and items[-1]["live"] and row.get("cancel_requested_at") is None:
            may_cancel = row["id"] in background_updates
        items[-1]["can_cancel"] = may_cancel and items[-1]["live"] and row.get("cancel_requested_at") is None
        items[-1]["cancel_requested"] = items[-1]["live"] and row.get("cancel_requested_at") is not None
        items[-1]["background_updates"] = background_updates.get(row["id"], [])
    return items


def _conversation_windows(rows: list[Any]) -> dict[str, tuple[Any, Any]]:
    from app.chat import agent_run_cards

    live = _live_conversation(rows)
    shown = [s for s in rows if s.message_count or (live is not None and s.id == live.id)]
    return agent_run_cards.conversation_windows(shown)


@router.get("/agents/{agent_ref}/runs", response_model=RunCardListResponse)
async def list_agent_conversation_runs(
    agent_ref: str,
    request: Request,
    session_id: str | None = Query(None, min_length=1, max_length=128),
    user: dict = Depends(require_chat_access),
):
    """The owner's scheduled and Run now runs of an agent that belong to one of their
    conversations with it: those that finished (or started, while live) inside the
    conversation's window. Without ``session_id``: the runs the first conversation will
    hold once it starts, while the caller has no conversation with the agent yet (an
    empty list once they have one). Anyone else the agent is shared with gets an
    empty list."""
    from app.chat import agent_run_cards
    from src.repositories import agent_runs_repo

    _reject_restricted_principal(user, "list agent runs")
    if session_id is not None:
        default_agent = await asyncio.to_thread(_default_background_agent, agent_ref, user)
        if default_agent is not None:
            from app.chat.copilot_background_runs import owned_parent, repository

            parent = await asyncio.to_thread(owned_parent, session_id, default_agent, user)
            if parent is not None:
                runs = await asyncio.to_thread(
                    repository().list_for_parent, session_id, user["id"], default_agent["id"]
                )
                items = await asyncio.to_thread(_agent_run_cards, default_agent, runs, user)
                return {"items": items, "live": not parent.archived}
    agent, _repo, rows = await asyncio.to_thread(_agent_conversations, agent_ref, request, user)
    background_rows = []
    bound_parent = None
    if session_id is not None:
        from app.chat.copilot_background_runs import owned_parent, repository

        bound_parent = await asyncio.to_thread(owned_parent, session_id, agent, user)
        if bound_parent is not None:
            background_rows = await asyncio.to_thread(repository().list_for_parent, session_id, user["id"], agent["id"])
    live = _live_conversation(rows)
    live_id = live.id if live is not None else None
    windows = _conversation_windows(rows)
    if session_id is not None and session_id not in windows:
        if bound_parent is not None:
            items = await asyncio.to_thread(_agent_run_cards, agent, background_rows, user)
            return {"items": items, "live": not bound_parent.archived}
        raise HTTPException(status_code=404, detail={"code": "session_not_found"})
    is_live = session_id is not None and session_id == live_id
    if not _owned_agent_runs(agent, user) or (session_id is None and windows):
        return {"items": [], "live": is_live}
    if session_id is None:
        start, end = datetime.now(UTC) - agent_run_cards.FIRST_WINDOW_LOOKBACK, None
    else:
        start, end = windows[session_id]
    run_rows = await asyncio.to_thread(
        lambda: agent_runs_repo().list_schedule_runs_in_window(str(agent["id"]), str(user["id"]), start=start, end=end)
    )
    run_rows = [*run_rows, *background_rows]
    items = await asyncio.to_thread(_agent_run_cards, agent, run_rows, user)
    return {"items": items, "live": is_live}


@router.get("/agents/{agent_ref}/runs/{run_id}", response_model=RunCard)
async def get_agent_conversation_run(
    agent_ref: str,
    run_id: str,
    user: dict = Depends(require_chat_access),
):
    """One scheduled or Run now run of the caller's agent as its result card, with the findings and files."""
    background = await asyncio.to_thread(_default_background_run, agent_ref, run_id, user)
    if background is not None:
        agent, run, _binding = background
        items = await asyncio.to_thread(_agent_run_cards, agent, [run], user)
        return items[0]
    agent = await asyncio.to_thread(_conversation_agent, agent_ref, user)
    run = await asyncio.to_thread(_owned_schedule_run, agent, run_id, user)
    items = await asyncio.to_thread(_agent_run_cards, agent, [run], user)
    return items[0]


@router.get("/agents/{agent_ref}/runs/{run_id}/conversation", response_model=RunConversationResponse)
async def get_agent_run_conversation(
    agent_ref: str,
    run_id: str,
    request: Request,
    user: dict = Depends(require_chat_access),
):
    """Which of the caller's conversations with the agent holds this run's card."""
    from app.chat import agent_run_cards

    default_background = await asyncio.to_thread(_default_background_run, agent_ref, run_id, user)
    if default_background is not None:
        return {"session_id": default_background[2]["parent_session_id"], "live": True}
    agent, _repo, rows = await asyncio.to_thread(_agent_conversations, agent_ref, request, user)
    run = await asyncio.to_thread(_owned_schedule_run, agent, run_id, user)
    from app.chat.copilot_background_runs import owned_binding

    background = await asyncio.to_thread(owned_binding, run_id, agent, user)
    if background is not None:
        return {"session_id": background["parent_session_id"], "live": True}
    live = _live_conversation(rows)
    live_id = live.id if live is not None else None
    found = agent_run_cards.window_containing(_conversation_windows(rows), agent_run_cards.run_moment(run))
    if found is None:
        raise HTTPException(status_code=404, detail={"code": "conversation_not_found"})
    return {"session_id": found, "live": found == live_id}


#: The web's label for a session whose agent has no name to show — an
#: unnamed session (attributed to the caller's own default agent, see
#: create_session) or one whose named agent has since been deleted.
_DEFAULT_AGENT_LABEL = "Default agent"

#: Page size when a caller asks for paging at all (any of
#: archived/all/limit/cursor). Named because the desktop's rail and the
#: /chats page both ask for a page, and a literal in two places is how they
#: come to disagree about what "a page" is.
SESSIONS_DEFAULT_PAGE_SIZE = 50
SESSIONS_MAX_PAGE_SIZE = 200


def _agent_label(agent_id: str | None, cache: dict[str, str]) -> str:
    """The web page's label for ``agent_id`` — the agent's own name, or
    ``_DEFAULT_AGENT_LABEL`` when there is no agent or the lookup fails.
    CROSS-PLAN REQUEST (desktop step): the desktop's rail shows this next to
    ``agent_id``. Memoized per-request in ``cache`` — a caller's session list
    often repeats the same agent_id many times over, and this would otherwise
    be an N+1 lookup per listing.

    A DELETED agent keeps its name here. Agents are soft-deleted, so the name
    is still held, and relabelling its conversations as the default agent's
    is a false claim about who answered — the same row's `agent_deleted`
    says it is gone. Two fields on one row must not disagree about that.
    """
    if not agent_id:
        return _DEFAULT_AGENT_LABEL
    if agent_id in cache:
        return cache[agent_id]
    try:
        agent = agents_repo().get_by_id(agent_id)
    except Exception:  # noqa: BLE001 - a lookup failure degrades to the default label, never a 500
        agent = None
    label = _DEFAULT_AGENT_LABEL
    if agent:
        name = agent.get("name")
        if isinstance(name, str) and name.strip():
            label = name
    cache[agent_id] = label
    return label


def _without_hidden_agents(user_id: str, rows: list[Any]) -> list[Any]:
    """Drop the conversations of agents that must not be listed at all.

    A /skills Preview runs as a deliberately invisible scratch agent; its
    SESSION was the one place that machinery reached the caller's own list,
    where it read as an ordinary chat with nothing beside it. Resolved for
    the whole list at once — this endpoint is fetched on every rail page and
    its unpaged session list has no LIMIT, so a per-row lookup was a round
    trip per conversation the caller has ever had.
    """
    hidden = hidden_session_agent_ids(user_id, (s.agent_id for s in rows))
    if not hidden:
        return rows
    return [s for s in rows if s.agent_id not in hidden]


def _without_private_under_view_as(rows: list[Any], user: dict) -> list[Any]:
    hidden = session_audience.hidden_ids_under_view_as(rows, user)
    return [s for s in rows if str(getattr(s, "id", "") or "") not in hidden]


def _project_sessions(
    user_id: str,
    rows: list[Any],
    agent_label_cache: dict[str, str],
    subject_of: Callable[[Any], dict | None] | None = None,
) -> list[dict]:
    """Project a list of conversations onto the wire, resolving WHO answered
    and WHICH nobody started once for the whole list rather than per row.

    `unattended` is keyed on the run's own trigger, never on the surface:
    `agnes chat <slug>` opens a `Surface.API` session exactly as a schedule
    does, so keying on transport told a person the conversation they were
    typing was machine-generated. Empty where runs cannot be read.

    `display` is the agent's name, ready to render. The bare `agent_id` is an
    opaque string, so every client that wanted to show the agent had to fetch
    `/api/v1/agents` itself and join — which `rail_history.js` (this list's
    other renderer) does not do, and which silently drops a DELETED agent on
    the floor because that endpoint filters tombstones out. See
    `app.chat.agent_display` for why that mattered.
    """
    from app.chat import copilot_choice

    unattended = unattended_session_ids(s.id for s in rows)
    display = resolve_agent_display(user_id, (s.agent_id for s in rows))
    offered = frozenset(copilot_choice.models())
    statuses = read_session_statuses([s.id for s in rows])
    return [
        _session_row(s, agent_label_cache, subject_of, status=statuses.get(s.id))
        | _attribution_fields(s, display, unattended)
        | _model_fields(s, display, offered)
        for s in rows
    ]


def _model_fields(s: Any, display: dict[str, AgentDisplay], offered: frozenset[str]) -> dict:
    from app.chat import copilot_choice

    shown = display.get(s.agent_id) if s.agent_id else None
    fixed = shown.model if shown is not None and not shown.deleted else None
    return {
        "model": None if fixed else copilot_choice.chosen_model(s, offered=offered),
        "agent_model": fixed,
    }


def _checked_model_choice(model: str, *, agent_id: str | None, surface: str) -> str:
    from app.chat import copilot_choice
    from src.repositories import agents_repo

    offered = copilot_choice.models()
    agent = agents_repo().get_by_id(agent_id, include_managed=True) if agent_id else None
    if not offered or agent is None or agent.get("deleted_at") is not None or surface != Surface.WEB.value:
        raise HTTPException(
            status_code=409,
            detail={
                "kind": "model_choice_unavailable",
                "hint": "A model can be chosen only for a web conversation with an agent, from the models an admin listed.",
            },
        )
    if agent.get("model"):
        raise HTTPException(
            status_code=409,
            detail={"kind": "model_choice_locked", "hint": f"This agent always runs on {agent['model']}."},
        )
    if model not in offered:
        raise HTTPException(
            status_code=422,
            detail={"kind": "model_not_allowed", "hint": "Choose one of: " + ", ".join(offered)},
        )
    return model


def _with_answered(rows: list[dict], heads: dict[str, ConversationHead] | None) -> list[dict]:
    if heads is None:
        return rows
    return [row | {"answered": answered(heads.get(row["id"]))} for row in rows]


def _attribution_fields(s: Any, display: dict[str, AgentDisplay], unattended: set[str]) -> dict:
    """The fields that say WHO answered a conversation and WHETHER anybody
    started it — resolved for the whole page by `_project_sessions` and merged
    onto `_session_row`'s base shape. Kept apart from that row so the base
    projection stays exactly what the paging tests exercise."""
    shown = display.get(s.agent_id) if s.agent_id else None
    return {
        # The same answer, ready to render. `agent_name` is null for a
        # session that predates the column, for a /skills Preview's scratch
        # identity, and for an agent that no longer resolves — all three
        # mean "say nothing", which is what a client must do rather than
        # guess. `agent_is_default` is what a client keys the instance's own
        # brand name on (the seeded default row is literally named
        # "Default", which answers "who am I talking to" with the
        # mechanism). `agent_deleted` keeps a removed agent's name on
        # screen instead of silently reattributing its conversations.
        "agent_name": shown.name if shown else None,
        # No agent recorded is the DEFAULT agent's conversation: before this
        # column existed there was one chat and it was that one. Saying "we
        # do not know" is true of the column and false about the world, and
        # it left every pre-agents conversation unmarked in the list.
        # True for a session with NO agent recorded — but NOT for one whose
        # agent we tried to read and could not, which resolves to an empty
        # `AgentDisplay` and must stay unknown rather than claiming the
        # default agent answered.
        "agent_is_default": shown.is_default if shown else True,
        "agent_unresolved": bool(shown and not shown.name and not shown.is_default),
        # Derived here, not in the browser: three renderers draw this mark
        # and only two of them are JavaScript. See `agent_display.initials`.
        "agent_initials": shown.initials if shown else "",
        "agent_deleted": shown.deleted if shown else False,
        # Nobody was at the keyboard for this one — a schedule came due, or
        # another agent delegated to it. NOT "it arrived over the API":
        # see `unattended_session_ids`.
        "unattended": s.id in unattended,
    }


SESSION_SUBJECT_RESOLUTION_CAP = 50


def _resolve_session_subjects(sessions: list[Any], user: dict) -> dict[tuple[str, str], dict | None]:
    """The synchronous half of a listing's subject projection: resolves every
    DISTINCT ``(profile, profile_subject_id)`` pair in ``sessions`` — up to
    :data:`SESSION_SUBJECT_RESOLUTION_CAP` — via `profile_subject_summary`,
    which does an artifact read and a grant check."""
    resolved: dict[tuple[str, str, int | None], dict | None] = {}
    for s in sessions:
        key = _subject_key(s)
        if key is None or key in resolved or len(resolved) >= SESSION_SUBJECT_RESOLUTION_CAP:
            continue
        profile, subject, version = key
        resolved[key] = profile_subject_summary(profile, subject, user, version=version)
    return resolved


def _subject_key(s: Any) -> tuple[str, str, int | None] | None:
    """``(profile, subject, pinned version)`` for a profiled session, else
    ``None``. A companion is bound to ONE version (its stored binding), so
    its "Discussing" line names that version and two companions on the same
    artifact pinned to different versions resolve separately; every other
    profile keys on ``None`` and shows the head."""
    profile = getattr(s, "profile", None)
    subject = getattr(s, "profile_subject_id", None)
    if not profile or not subject:
        return None
    return (profile, subject, _companion_bound_version(s))


def _subject_resolver(subject_map: dict[tuple[str, str, int | None], dict | None]) -> Callable[[Any], dict | None]:
    """``_session_row``'s ``subject`` lookup for one listing — a pure dict
    lookup into ``subject_map``, already resolved off the event loop by
    :func:`_resolve_session_subjects`."""

    def _subject_of(s: Any) -> dict | None:
        key = _subject_key(s)
        return None if key is None else subject_map.get(key)

    return _subject_of


def _session_row(
    s: Any,
    agent_label_cache: dict[str, str],
    subject_of: Callable[[Any], dict | None] | None = None,
    *,
    status: dict | None,
) -> dict:
    """One conversation row, the shape both the legacy bare-array listing and
    the paged envelope project (spec §5.3)."""
    row = {
        "id": s.id,
        "surface": s.surface.value,
        "title": s.title,
        # Raw datetimes, not .isoformat(): DuckDB reads come back naive
        # (clock value UTC), and pre-stringifying bypasses the app's
        # datetime encoder (app/serialization.py) that labels them
        # `+00:00` — the browser then parses the offset-less string as
        # LOCAL time and every timestamp shifts by the viewer's UTC
        # offset after a reload.
        "started_at": s.started_at,
        "last_message_at": s.last_message_at,
        "message_count": s.message_count,
        "paused": s.sandbox_paused_at is not None,
        # See create_session: lets the composer's agent picker show WHO a
        # reopened conversation is with. Column has existed since v101;
        # it was simply never projected onto the wire.
        "agent_id": s.agent_id,
        "agent_label": _agent_label(s.agent_id, agent_label_cache),
        "agent_thread": getattr(s, "agent_thread", None),
        # Pin state for the history panel's Pinned group. `pinned_at` is
        # also exposed so a client can order pins itself; the repo already
        # returns pinned-first, so the flag alone is enough for the rail.
        "pinned": s.pinned_at is not None,
        "pinned_at": s.pinned_at,
        # Guaranteed boolean (never absent) so a client never has to special
        # case a row with no key here (spec §5.3).
        "archived": bool(s.archived),
        "status": status,
        # See create_session: lets a REOPENED artifact-discuss conversation
        # show the same "Discussing" line it opened with. None otherwise.
        "subject": subject_of(s) if subject_of is not None else None,
        "memory_off": bool(getattr(s, "memory_off", False) or False),
        "url": conversation_url(s.id),
    }
    bound = _companion_bound_version(s)
    if bound is not None:
        # An `artifact-companion` row says WHICH version it is bound to —
        # and nothing else of the binding (not the pin, not the stored
        # reference): the companion page continues a conversation only on
        # the version it is showing. Absent on every other row.
        row["profile_context"] = {"version": bound}
    artifact_chat = _artifact_chat_projection(s)
    if artifact_chat is not None:
        row["artifact_chat"] = artifact_chat
    return row


def _artifact_chat_projection(s: Any) -> dict | None:
    """``{"bound": bool}`` for a conversation about an artifact
    (``artifact-discuss`` / ``artifact-companion``) — whether it carries the
    artifact's chat settings (``app/chat/artifact_chat.py::is_artifact_
    bound``) — or ``None`` for any other row. Nothing of the binding itself
    (not the pin, not the stored reference) leaves the server. The finder
    adds ``refused`` when the per-turn gate would refuse the row now."""
    from app.chat.artifact_chat import is_artifact_bound, is_artifact_profile

    if not is_artifact_profile(getattr(s, "profile", None)):
        return None
    return {"bound": is_artifact_bound(s)}


def _companion_refusal(s: Any, user: dict, *, engine: bool = False) -> str | None:
    """The reason the per-turn gate would refuse a turn on row ``s`` as
    ``user`` right now, or ``None`` when it would pass (or ``s`` is not
    artifact-bound — a companion or a bound Discuss conversation).

    ``engine`` is whether the chat provider is one that cannot refresh a
    running persona (the embedded kai-agent engine,
    ``provides_own_credentials``): there the gate also refuses a pinned
    conversation whose pin's instructions changed since it was created
    (``companion_persona_changed`` — ``ChatManager._companion_persona_
    stale_on_engine``), so the finder must not hand such a row back as
    adoptable. Synchronous: artifact + agent reads."""
    from app.chat.artifact_chat import ArtifactChatBinding, is_artifact_bound, validate_artifact_chat
    from app.chat.artifact_companion import CompanionBinding, validate_binding

    if not is_artifact_bound(s):
        return None
    try:
        if getattr(s, "profile", None) == ARTIFACT_COMPANION_SLUG:
            resolution: Any = validate_binding(user, CompanionBinding.from_stored(getattr(s, "profile_context", None)))
        else:
            resolution = validate_artifact_chat(
                user, ArtifactChatBinding.from_stored(getattr(s, "profile_context", None))
            )
    except CompanionRefused as refused:
        return refused.reason
    except Exception:
        logger.warning("companion: could not validate row %s for the listing", getattr(s, "id", "?"), exc_info=True)
        return "companion_validation_failed"
    if engine and resolution.pin_fingerprint != (resolution.binding.pin_fingerprint or ""):
        return "companion_persona_changed"
    return None


def _provider_cannot_refresh_persona(request: Request) -> bool:
    """Whether this instance's chat provider keeps its own process and so
    cannot be handed a fresh persona (the kai-agent engine) — the provider
    ``ChatManager._companion_persona_stale_on_engine`` asks the same of."""
    mgr = getattr(request.app.state, "chat_manager", None)
    provider = getattr(mgr, "_provider", None)
    return getattr(provider, "provides_own_credentials", False) is True


def _artifact_subject_aliases(ref: str, user: dict) -> list[str]:
    """Every identifier the caller may know ``ref``'s artifact by — its
    internal id and CURRENT share id — when the caller can read it, else
    ``[]`` (the finder then matches ``ref`` alone, only among the caller's
    own rows, so nothing about an unreadable artifact is learned). A stale
    share id is deliberately absent: a row bound through a rotated link is
    refused by its own gate anyway. Synchronous: an artifact read + grant
    check."""
    from app.artifacts.access import agent_read_level, at_least, resolve_agent_artifact
    from app.auth.session_principal import PRINCIPAL_TYPES

    if isinstance(user, PRINCIPAL_TYPES) or not isinstance(user, dict):
        return []
    try:
        pub = resolve_agent_artifact(ref)
        if pub is None or not at_least(agent_read_level(user, pub, ref), "read"):
            return []
    except Exception:
        logger.warning("chat: could not resolve the aliases of subject %s", ref, exc_info=True)
        return []
    return [str(v) for v in (pub.get("id"), pub.get("share_id")) if v and str(v) != ref]


def _companion_bound_version(s: Any) -> int | None:
    """The version an ``artifact-companion`` row is bound to, from its
    persisted binding — ``None`` for any other row or a malformed one (the
    page then starts afresh; the turn gate refuses the row on its own)."""
    if getattr(s, "profile", None) != ARTIFACT_COMPANION_SLUG:
        return None
    ctx = getattr(s, "profile_context", None)
    version = ctx.get("version") if isinstance(ctx, dict) else None
    return version if isinstance(version, int) and not isinstance(version, bool) and version > 0 else None


#: The conversation list's ordering, component by component, exactly as the
#: repositories sort it (`pinned_at DESC NULLS LAST, last_message_at DESC
#: NULLS LAST, started_at DESC`) plus the row id as a total tie-break. Named
#: once because the paging cursor carries this key and `decode_key_cursor`
#: refuses a cursor of a different width — a cursor minted by a version that
#: ordered the list differently must not be applied to this one.
_SESSION_KEY_FIELDS = ("filter", "pinned_at", "last_message_at", "started_at", "id")


def _sessions_filter_mode(archived: bool, all_: bool) -> str:
    """Which LIST this request is paging — `all`, `archived` or `live`.

    Rides inside the cursor (Devin Review on #2529, round 9): a keyset
    cursor is a position in ONE result set, and `archived`/`all` choose
    between three different ones. An `all=true` cursor replayed without it
    used to apply an archived conversation's boundary to the live-only list
    and skip rows; now it answers `invalid_cursor`, the same rule the
    Library cursor's query fingerprint enforces.
    """
    if all_:
        return "all"
    return "archived" if archived else "live"


def _session_sort_key(s) -> tuple[str, str, str, str]:
    """One conversation's position in the list, as comparable strings.

    ISO-8601 sorts lexicographically in timestamp order, and `""` for a NULL
    sorts below every real timestamp — which under the descending comparison
    is exactly the repositories' `NULLS LAST`. The id last makes the key
    total, so two conversations that tie on all three timestamps still have
    a stable, reproducible order to page across.
    """

    def _iso(value) -> str:
        return value.isoformat() if value is not None else ""

    return (_iso(s.pinned_at), _iso(s.last_message_at), _iso(s.started_at), str(s.id))


def _session_boundary(key: tuple[str, ...]) -> tuple:
    """The cursor's ordering key as the repository wants it — real
    datetimes (or `None` for the NULL the empty string stands for) plus the
    row id. Raises nothing: `decode_key_cursor` already proved the width,
    and a value that is not a timestamp answers `invalid_cursor` here
    rather than paging from somewhere arbitrary."""
    from datetime import datetime as _dt

    _, pinned, last, started, row_id = key

    def _ts(raw: str, *, required: bool):
        if not raw:
            if required:
                raise_invalid_cursor()
            return None
        try:
            return _dt.fromisoformat(raw)
        except ValueError:
            raise_invalid_cursor()

    return (_ts(pinned, required=False), _ts(last, required=False), _ts(started, required=True), row_id)


@router.get("/overview", response_model=ChatsList)
async def get_chats_overview(
    request: Request,
    user: dict = Depends(require_chat_access),
):
    """The caller's conversations as the `/chats` page lists them.

    Own conversations (archived included) plus co-drive conversations shared with the
    caller, each with its agent, surface and lifecycle state, and the tallies the
    page's filters offer.
    """
    _reject_restricted_principal(user, "list conversations")
    return await asyncio.to_thread(build_chats_list, request.app, user, look_next(request))


@router.get(
    "/sessions",
    response_model=list[ChatSessionRow] | ChatSessionsPage,
    response_model_exclude_unset=True,
    dependencies=[Depends(request_memo_scope)],
)
def list_sessions(
    request: Request,
    archived: bool = Query(False, description="Only archived conversations"),
    all_: bool = Query(False, alias="all", description="Archived and live together"),
    # No `le=` here on purpose (task-13 final-review I-3, mirroring `app/api/
    # library.py`'s own Finding 9, task-2-review): FastAPI's own range
    # validation answers a bare `422` with no `{"error", "message"}` body,
    # which `cli.commands.chat._unwrap_chat_error` cannot parse — it
    # degrades to `request_failed` and drops the real ceiling. Checked below
    # instead, via the shared `app.cursor.check_limit`, so this route
    # answers the identical typed `400 invalid_query` the Library route
    # does.
    limit: int | None = Query(None, ge=1),
    cursor: str | None = Query(None),
    profile: str | None = Query(None, description="Find this builder's conversation instead of the history"),
    subject: str | None = Query(
        None,
        description=(
            "What that builder is building (an agent id); for profile=artifact-discuss the artifact, "
            "by its id or share id — the newest conversation bound to it is returned; for "
            "profile=workflow-designer the workflow — the newest conversation is returned, then the "
            "latest earlier one with messages"
        ),
    ),
    version: int | None = Query(
        None, ge=1, description="With profile=artifact-companion: the bound artifact version the conversation is about"
    ),
    collapse: bool = Query(
        False,
        description=(
            "Show only the newest of several conversations that asked the same single question, "
            "as the web sidebar does. Off by default, so every conversation is listed"
        ),
    ),
    user: dict = Depends(require_chat_access),
):
    """The caller's conversations, pinned first then by last message.

    Shape contract (spec §8, backward compatible across one minor version):
    a call with NO new parameter returns the historical bare array the web
    rail reads; any of `archived`/`all`/`limit`/`cursor` opts into the paged
    envelope `{"sessions": [...], "next_cursor": ...}`.
    """
    # Seven sibling routes on this router carry this guard; this one never did,
    # so a restricted principal got a 500 (``user["email"]`` on a frozen
    # dataclass) where 403 is the answer. Listing "your" conversations has no
    # restricted-principal meaning anyway — a co-session has no single identity
    # whose history this would be, and an agent-session must not enumerate its
    # owner's.
    _reject_restricted_principal(user, "list conversations")
    check_limit(limit, SESSIONS_MAX_PAGE_SIZE)
    repo = _get_repo(request)
    # A builder asking for its own conversation, not a history read: a
    # profiled session is deliberately absent from every list below, so
    # without this the page had no way to find the transcript it opened
    # last time and started a fresh session on every reload (0145).
    if profile is not None or subject is not None:
        if not profile or not subject:
            raise HTTPException(
                status_code=400,
                detail={
                    "kind": "invalid_query",
                    "hint": "profile and subject go together — name the builder and what it is building.",
                },
            )
        # `version` narrows a companion lookup to the conversation bound to
        # that version: the finder alone answers the NEWEST per subject, so
        # a page showing v3 never found v3's conversation once a v4 one
        # existed. Ignored for any other profile (nothing is bound there).
        bound = version if profile == ARTIFACT_COMPANION_SLUG else None
        if profile == WORKFLOW_DESIGNER_SLUG:
            from app.chat.workflow_designer import require_designer_access

            try:
                require_designer_access(subject, user)
            except CompanionRefused as refused:
                raise refused.http() from refused
            designer = repo.find_profile_sessions(user["email"], profile, subject)
            if not designer or session_audience.hidden_under_view_as(designer[0], user):
                return []
            designer = [s for s in designer if not session_audience.hidden_under_view_as(s, user)]
            return _project_sessions(
                user["id"], designer, {}, _subject_resolver(_resolve_session_subjects(designer, user))
            )
        if profile == ARTIFACT_DISCUSS_SLUG:
            # The conversation BOUND to this artifact (#2983, PM decision
            # 3: adopt the newest), matched by the internal id AND the
            # share id the caller can reach it by — a reader opening the
            # page by one must find the conversation started by the other.
            aliases = _artifact_subject_aliases(subject, user)
            found = repo.find_profile_session(
                user["email"], profile, subject, subject_aliases=aliases, artifact_bound=True
            )
        else:
            found = repo.find_profile_session(user["email"], profile, subject, version=bound)
        if found is None or session_audience.hidden_under_view_as(found, user):
            return []

        engine = _provider_cannot_refresh_persona(request)

        def _project() -> dict:
            subject_map = _resolve_session_subjects([found], user)
            row = _project_sessions(user["id"], [found], {}, _subject_resolver(subject_map))[0]
            # A companion row the per-turn gate would refuse (the pin moved,
            # chat switched off, the version gone) is still THE row for
            # this subject — but a page that adopts it is trapped: every
            # send is refused. Say so, with the gate's own reason, so the
            # page starts afresh instead. Same validator as every turn.
            refused = _companion_refusal(found, user, engine=engine)
            if refused is not None and isinstance(row.get("profile_context"), dict):
                row["profile_context"]["refused"] = refused
            if refused is not None and isinstance(row.get("artifact_chat"), dict):
                row["artifact_chat"]["refused"] = refused
            return row

        return [_project()]
    agent_label_cache: dict[str, str] = {}
    paged = archived or all_ or limit is not None or cursor is not None
    if not paged:
        sessions = _without_private_under_view_as(
            _without_hidden_agents(
                user["id"], repo.list_sessions(user["email"], hide_agent_threads=_hidden_agent_threads())
            ),
            user,
        )
        heads = read_heads(repo, sessions) if look_next(request) else None
        sessions = curate_history(
            sessions,
            heads,
            keep_unasked=True,
            collapse_repeats=collapse,
            plain_agents=default_agent_ids(user.get("id")) if collapse else (),
        )
        subject_map = _resolve_session_subjects(sessions, user)
        return _with_answered(
            _project_sessions(user["id"], sessions, agent_label_cache, _subject_resolver(subject_map)), heads
        )

    mode = _sessions_filter_mode(archived, all_)
    try:
        key = decode_key_cursor(cursor, parts=len(_SESSION_KEY_FIELDS))
    except ValueError:
        raise_invalid_cursor()
    if key is not None and key[0] != mode:
        # The cursor belongs to a different list (live vs archived vs all).
        raise_invalid_cursor()
    size = limit or SESSIONS_DEFAULT_PAGE_SIZE
    # KEYSET, not an offset (round 5), and resolved BY THE REPOSITORY (round
    # 9): this list is rebuilt and re-sorted per request, so an offset is not
    # a position in it — and loading the caller's whole history to slice one
    # page out of it in Python made every page cost the whole list. The
    # boundary and the limit go into the query; a page costs a page.
    #
    # Traversal is deliberately NOT a snapshot: a conversation that moves
    # AHEAD of the boundary mid-traversal (it gets pinned, or answers) is
    # not repeated, and one that moves BEHIND it can be missed — the list a
    # caller is walking is live. What the keyset guarantees is that no row
    # is served twice and no row is skipped merely because its neighbours
    # moved.
    after = _session_boundary(key) if key is not None else None
    # One row beyond the page decides `next_cursor` without counting the rest.
    rows = repo.list_sessions(
        user["email"],
        include_archived=all_,
        archived_only=archived and not all_,
        after=after,
        limit=size + 1,
        hide_agent_threads=_hidden_agent_threads(),
    )
    more = len(rows) > size
    window = rows[:size]
    # The cursor is minted from the LAST FETCHED row of the window, before the
    # visibility filter below — a hidden row is still a position in the
    # underlying list, and dropping it from the boundary would re-serve or
    # skip its neighbours.
    next_cursor = encode_key_cursor((mode, *_session_sort_key(window[-1]))) if more and window else None
    # Project only the page (task-5-review Important 4): `_session_row` does
    # an agent-label lookup per distinct agent id.
    window = _without_private_under_view_as(_without_hidden_agents(user["id"], window), user)
    subject_map = _resolve_session_subjects(window, user)
    page = _project_sessions(user["id"], window, agent_label_cache, _subject_resolver(subject_map))
    return {"sessions": page, "next_cursor": next_cursor}


#: Session states the owning gateway publishes while a turn is not at rest
#: (`app/chat/session_status.py::derive_state`): an answer being written, or
#: a card the turn is parked on.
_BUSY_SESSION_STATES = frozenset({"running", "awaiting_approval", "awaiting_answer"})


def _companion_copy_stale_after_seconds() -> int:
    """`chat.companion_copy_stale_after_seconds` — how long an unanswered
    user turn counts as "in flight" when no session status was ever
    published for the conversation. Read per call (`/admin/server-config`)."""
    from app.instance_config import get_value

    try:
        return max(0, int(get_value("chat", "companion_copy_stale_after_seconds", default=1800)))
    except (TypeError, ValueError):
        return 1800


TurnState = Literal["running", "possibly_running", "uncertain", "idle"]

_TURN_STATUS_TAIL = 50


@dataclass(frozen=True)
class TurnStatus:
    state: TurnState
    last_assistant_message_id: str | None

    @property
    def in_flight(self) -> bool:
        return self.state in ("running", "possibly_running")


class TurnRecordResponse(BaseModel):
    """One tracked turn of a conversation when durable chat turns are on.
    `state` is `queued`, `running`, `stale` (its owner stopped renewing),
    `quiescing` (its sandbox is being stopped before input is accepted) or the
    turn's outcome (`completed`, `stopped`, `failed`, `interrupted`, `not_answered`);
    `exec_state` and `evidence` are the execution lifecycle and completion
    proof that the outcome is separate from. `stop` is `requested` once a Stop
    was asked for, `confirmed` only when the turn's execution is proven over and
    `unconfirmed` once the bounded retries ran out without proof (later proof can
    still confirm it)."""

    turn_id: str
    seq: int
    state: str
    exec_state: str
    evidence: str
    stop: Literal["requested", "confirmed", "unconfirmed"] | None = None


class TurnStatusResponse(BaseModel):
    """Best-effort answer to "is an answer still being written for this
    conversation": `running` (the owning gateway or a fresh busy snapshot says
    so), `possibly_running` (an unanswered question inside the staleness
    window), `uncertain` (the evidence expired without a completion proof) or
    `idle`. `last_assistant_message_id` is the newest persisted answer, for
    reconciling a rendered transcript. `turns` lists every pending turn plus
    the ones asked for with `turn_ids`, whatever their state, and is empty
    unless durable chat turns are on."""

    state: TurnState
    last_assistant_message_id: str | None = None
    turns: list[TurnRecordResponse] = Field(default_factory=list)
    durable: bool | None = None


class ReissuedTicket(BaseModel):
    """A fresh one-shot WS ticket for an existing conversation, and whether an answer is still being written."""

    id: str
    ws_ticket: str
    ws_url: str
    turn_in_flight: bool
    turn_status: TurnStatusResponse


_MAX_TRACKED_TURN_IDS = 20


def _turn_status_response(status: TurnStatus, snapshot: TurnSnapshot | None) -> TurnStatusResponse:
    if snapshot is None:
        return TurnStatusResponse(state=status.state, last_assistant_message_id=status.last_assistant_message_id)
    return TurnStatusResponse(
        state=status.state,
        last_assistant_message_id=status.last_assistant_message_id,
        turns=[TurnRecordResponse(**turn) for turn in snapshot.records],
        durable=snapshot.tracked,
    )


def _parse_turn_ids(raw: str | None) -> list[str]:
    ids = list(dict.fromkeys(part.strip() for part in (raw or "").split(",") if part.strip()))
    if len(ids) > _MAX_TRACKED_TURN_IDS:
        raise HTTPException(422, f"turn_ids accepts at most {_MAX_TRACKED_TURN_IDS} ids")
    return ids


def _aware(stamp: datetime) -> datetime:
    return stamp if stamp.tzinfo is not None else stamp.replace(tzinfo=UTC)


def _parse_stamp(stamp: Any) -> datetime | None:
    if not isinstance(stamp, str):
        return None
    try:
        return _aware(datetime.fromisoformat(stamp))
    except ValueError:
        return None


def _resolve_turn_state(mgr: Any, chat_id: str, tail: list[Any]) -> TurnState:
    if mgr is not None and mgr.is_turn_in_flight(chat_id):
        return "running"
    stale_after = _companion_copy_stale_after_seconds()
    now = datetime.now(UTC)
    latest = tail[0] if tail else None
    latest_at = _aware(latest.created_at) if latest is not None and latest.created_at is not None else None
    snapshot = read_session_status(chat_id)
    snapshot_state = snapshot.get("state") if isinstance(snapshot, dict) else None
    snapshot_at = _parse_stamp(snapshot.get("at")) if isinstance(snapshot, dict) else None
    if snapshot_state and snapshot_at is not None:
        if snapshot_state in _BUSY_SESSION_STATES:
            if (now - snapshot_at).total_seconds() <= stale_after:
                return "running"
            answered_since = (
                latest is not None and latest.role == "assistant" and latest_at is not None and latest_at > snapshot_at
            )
            return "idle" if answered_since else "uncertain"
        contradicted = (
            latest is not None and latest.role == "user" and latest_at is not None and latest_at > snapshot_at
        )
        if not contradicted:
            return "idle"
        return "possibly_running" if (now - latest_at).total_seconds() <= stale_after else "uncertain"
    if latest is None or latest.role != "user" or latest_at is None:
        return "idle"
    return "possibly_running" if (now - latest_at).total_seconds() <= stale_after else "idle"


def turn_status(mgr: Any, repo: ChatRepository, chat_id: str) -> TurnStatus:
    tail = repo.list_recent_messages(chat_id, limit=_TURN_STATUS_TAIL)
    last_assistant = next((m.id for m in tail if m.role == "assistant"), None)
    return TurnStatus(_resolve_turn_state(mgr, chat_id, tail), last_assistant)


def _companion_turn_in_flight(mgr: Any, repo: ChatRepository, chat_id: str) -> bool:
    return turn_status(mgr, repo, chat_id).in_flight


class OpenInFullChatResponse(BaseModel):
    """``POST /api/chat/sessions/{chat_id}/open-in-full-chat``: the NEW
    session's id and the web page that opens it."""

    id: str
    url: str
    messages_copied: int


def _all_messages(repo: ChatRepository, chat_id: str) -> list[Any]:
    """Every message of ``chat_id``, oldest first — ``list_messages`` pages
    by 500 and a companion transcript may be longer."""
    rows: list[Any] = []
    after_id: str | None = None
    while True:
        page = repo.list_messages(chat_id, after_id=after_id, limit=500)
        rows.extend(page)
        if len(page) < 500:
            return rows
        after_id = page[-1].id


@router.post(
    "/sessions/{chat_id}/open-in-full-chat",
    status_code=201,
    response_model=OpenInFullChatResponse,
)
async def open_in_full_chat(
    chat_id: str,
    request: Request,
    user: dict = Depends(require_chat_access),
):
    """Copy an ``artifact-companion`` conversation into a NEW full-policy
    ``artifact-discuss`` session on the same artifact (Ask Agnes phase 2,
    spec §11 P3): the whole transcript, verbatim, so the reader carries on
    in ``/chat`` with every tool their own chat has. The companion session
    itself is never upgraded in place — it stays what it is, bound to its
    version, and the page can keep using it.

    Owner-only, and only while the companion's binding still validates
    (``validate_binding`` — the same 404/409 every companion turn answers),
    so a reader who lost the artifact, or whose artifact's chat was turned
    off, cannot use the copy as a way around the gate. The new session is
    created exactly as ``POST /api/chat/sessions`` creates a
    ``{profile: "artifact-discuss", profile_context: {artifact_id}}``
    session — the discuss context rendered as the caller (its own 404),
    the reader's DEFAULT agent, the web surface — and then filled from the
    companion's rows: role, content, parts/tool calls, model and sender;
    token counts are NOT copied (they were spent on the companion and would
    count against the new session's budget twice). Its sandbox sees the
    history through the ordinary restore context when it first spawns.

    Postgres-only (a companion is): the frozen DuckDB app-state backend
    answers the typed 501.
    """
    from app.chat.artifact_companion import CompanionBinding, is_companion_session, validate_binding
    from app.chat.profiles import ARTIFACT_DISCUSS_SLUG

    _reject_restricted_principal(user, "open a conversation in full chat")
    repo = _get_repo(request)
    source = repo.get_session(chat_id)
    if source is None or source.user_email != user["email"]:
        raise HTTPException(404)
    if not repo.profile_context_supported:
        raise RequiresPostgresBackend("artifact companion chat (chat_sessions.profile_context)")
    if not is_companion_session(source):
        raise HTTPException(status_code=409, detail={"error": "not_a_companion_session"})
    if await asyncio.to_thread(_companion_turn_in_flight, _get_manager(request), repo, chat_id):
        # The answer being written is not persisted until the turn ends: a
        # copy taken now would carry the question without its answer. The
        # page disables the button while busy; this is the server's half.
        raise HTTPException(status_code=409, detail={"error": "companion_busy"})

    def _validate():
        try:
            return validate_binding(user, CompanionBinding.from_stored(source.profile_context))
        except CompanionRefused as refused:
            raise refused.http() from refused

    resolution = await asyncio.to_thread(_validate)
    ref = resolution.binding.artifact_id
    # The discuss context, rendered as the caller — the same call
    # `create_session` makes for a "Discuss in Agnes" session.
    context_text = await asyncio.to_thread(render_profile_context, ARTIFACT_DISCUSS_SLUG, {"artifact_id": ref}, user)
    mgr = _get_manager(request)
    origin = await asyncio.to_thread(origin_for_request, request, user)

    async def _create_discuss():
        return await mgr.create_session(
            user_email=user["email"],
            surface=Surface.WEB,
            title=source.title,
            profile=ARTIFACT_DISCUSS_SLUG,
            profile_subject_id=ref,
            agent_id=_default_agent_id(user["id"]),
            profile_context=context_text,
            # The source stays out of the create's empty-session sweep: an
            # EMPTY companion whose runner the retry below released would
            # otherwise be archived by the create that copies it.
            keep_session_ids={chat_id},
            origin=origin,
        )

    try:
        s = await _create_discuss()
    except ConcurrencyCapHit as exc:
        # The reader is LEAVING the companion, and its live runner may be
        # the very slot the new conversation needs (found live: a reader
        # with several conversations open was refused the copy for the
        # conversation they were closing). When the cap counted the
        # companion — or could not say which sessions it counted (the
        # producer-side path names none) — and THIS gateway holds its
        # runner, the runner is released (the ROW stays: never archived,
        # so the page can resume it; the reader's data-app preview tokens
        # stay too — leaving a companion is not a session end) and the
        # create is retried once. A cap held by OTHER conversations, or a
        # companion live on another gateway, leaves it as it was: the
        # general kill path would archive the row on the cross-gateway
        # branch, and releasing from here would free nothing.
        if exc.session_ids and chat_id not in exc.session_ids:
            raise _concurrency_cap_http(exc) from exc
        if not mgr.is_live_here(chat_id):
            raise _concurrency_cap_http(exc) from exc
        try:
            await mgr.kill(chat_id, reason="open_in_full_chat", revoke_preview_tokens=False)
        except Exception:
            logger.exception("open-in-full-chat: releasing the companion runner %s failed", chat_id)
            raise _concurrency_cap_http(exc) from exc
        try:
            s = await _create_discuss()
        except ConcurrencyCapHit as again:
            raise _concurrency_cap_http(again) from again

    def _copy() -> tuple[int, int]:
        from app.chat.sandbox_uploads import rescope_referenced_uploads

        rows = _all_messages(repo, chat_id)
        for m in rows:
            repo.append_message(
                session_id=s.id,
                role=m.role,
                content=m.content,
                tool_calls=m.tool_calls,
                parts=m.parts,
                model=m.model,
                sender_email=m.sender_email,
            )
        rescoped = rescope_referenced_uploads(
            user["email"], (m.content for m in rows if m.role == "user"), s.id, source_chat_id=chat_id
        )
        return len(rows), rescoped

    try:
        copied, rescoped = await asyncio.to_thread(_copy)
    except Exception as exc:
        # The target was created before the copy; a read or write failing
        # part-way must not leave a half-copied conversation in the rail (or
        # holding a concurrency slot). Remove it so a retry starts clean.
        logger.warning("open-in-full-chat copy failed for %s; removing %s", chat_id, s.id, exc_info=True)
        try:
            await asyncio.to_thread(repo.hard_delete_session, s.id)
            await asyncio.to_thread(purge_chat_sessions, [s.id], user["id"])
        except Exception:
            logger.exception("open-in-full-chat: could not remove the partial copy %s", s.id)
        raise HTTPException(status_code=503, detail={"error": "copy_failed"}) from exc
    log_safe(
        user_id=user["id"],
        action="chat.session.open_in_full_chat",
        resource=f"session:{s.id}",
        params={"source_session_id": chat_id, "messages": copied, "uploads_rescoped": rescoped},
    )
    return {"id": s.id, "url": f"/chat?session={s.id}", "messages_copied": copied}


class PinSessionBody(BaseModel):
    pinned: bool


class SessionPinnedResponse(BaseModel):
    """``PUT /api/chat/sessions/{chat_id}/pin``: the session's new pin state."""

    id: str
    pinned: bool


@router.put("/sessions/{chat_id}/pin", response_model=SessionPinnedResponse)
async def set_session_pinned(
    chat_id: str,
    body: PinSessionBody,
    request: Request,
    user: dict = Depends(require_chat_access),
):
    """Pin or unpin a conversation in the caller's history panel.

    Ownership-gated the same way as archive/messages: 404 (never 403) when the
    session doesn't exist or belongs to someone else, so the endpoint can't be
    used to probe for other users' session ids. Idempotent — pinning an already
    pinned session just re-stamps ``pinned_at``, which re-orders it to the front
    of the Pinned group.

    Pinning an ARCHIVED conversation is refused (409): a pin means "keep this at
    the top of my list" and archiving means "this is not in my list", so the two
    states contradict each other — ``archive_session`` clears the pin for the
    same reason. Restore it first if you want it back on the shelf. UNpinning is
    always allowed, so a row pinned before this invariant existed can still be
    tidied up.
    """
    _reject_restricted_principal(user, "pin a conversation")
    repo = _get_repo(request)
    s = repo.get_session(chat_id)
    if s is None or s.user_email != user["email"]:
        raise HTTPException(404)
    if body.pinned and s.archived:
        raise HTTPException(
            409,
            detail={
                "error": "session_archived",
                "message": "This conversation is archived. Restore it before pinning it.",
            },
        )
    repo.set_pinned(chat_id, body.pinned)
    return {"id": chat_id, "pinned": body.pinned}


# Long enough for a descriptive sentence, short enough that the row's own
# ellipsis stays the thing that truncates it in the UI. The auto-title path
# (Haiku) already produces titles well inside this.
_TITLE_MAX = 200


def _validated_title(raw: str) -> str:
    title = raw.strip()
    if not title:
        raise HTTPException(
            status_code=400,
            detail={"kind": "invalid_title", "hint": "Title cannot be empty."},
        )
    if len(title) > _TITLE_MAX:
        raise HTTPException(
            status_code=400,
            detail={"kind": "invalid_title", "hint": f"Title cannot exceed {_TITLE_MAX} characters."},
        )
    if not is_plain_text(title):
        raise HTTPException(
            status_code=400,
            detail={
                "kind": "invalid_title",
                "hint": "Title must be plain text (no line breaks, control or invisible formatting characters).",
            },
        )
    return title


class RenameSessionBody(BaseModel):
    title: str


class SessionRenamedResponse(BaseModel):
    """``PUT /api/chat/sessions/{chat_id}/title``: the session's new title."""

    id: str
    title: str


@router.get("/models", response_model=ChatModelChoices)
def list_model_choices(user: dict = Depends(require_chat_access)):
    """The models a person may choose for a conversation, and how long a provider keeps a conversation cached."""
    from app.chat import copilot_choice

    return {"models": copilot_choice.models(), "cache_seconds": copilot_choice.CACHE_SECONDS}


class SessionModelBody(BaseModel):
    model: str | None = Field(default=None, max_length=128)


@router.put("/sessions/{chat_id}/model", response_model=SessionModelResponse)
def set_session_model(
    chat_id: str,
    body: SessionModelBody,
    request: Request,
    user: dict = Depends(require_chat_access),
):
    """Choose the model of one of the caller's conversations, or clear the choice with ``null``."""
    from app.chat.session_status import read_executing_turn

    _reject_restricted_principal(user, "choose a conversation's model")
    repo = _get_repo(request)
    s = repo.get_session(chat_id)
    if s is None or s.user_email != user["email"]:
        raise HTTPException(404)
    model = body.model.strip() if body.model and body.model.strip() else None
    if model is not None:
        model = _checked_model_choice(model, agent_id=s.agent_id, surface=s.surface.value)
    if read_executing_turn(chat_id) is not None:
        raise HTTPException(
            status_code=409,
            detail={"kind": "turn_in_progress", "hint": "Wait for the reply to finish, then change the model."},
        )
    repo.set_model(chat_id, model)
    return {"id": chat_id, "model": model}


class FollowUpSuggestion(BaseModel):
    suggestion: str | None = None


@router.get("/sessions/{chat_id}/follow-up", response_model=FollowUpSuggestion)
def get_follow_up_suggestion(
    chat_id: str,
    request: Request,
    user: dict = Depends(require_chat_access),
):
    """One short follow-up question for the last answer of the caller's own conversation, or ``null``."""
    from app.chat.ask_follow_up import suggest_follow_up

    _reject_restricted_principal(user, "ask for a follow-up suggestion")
    repo = _get_repo(request)
    s = repo.get_session(chat_id)
    if s is None or s.user_email != user["email"]:
        raise HTTPException(404)
    from app.instance_config import get_agent_data_app_access_enabled

    if getattr(s, "profile", None) != DATA_APP_ASK_SLUG or not get_agent_data_app_access_enabled():
        return {"suggestion": None}
    tail = repo.list_recent_messages(chat_id, limit=_TURN_STATUS_TAIL)
    answer = next((m.content for m in tail if m.role == "assistant" and (m.content or "").strip()), "")
    return {"suggestion": suggest_follow_up(answer, user.get("id"))}


@router.put("/sessions/{chat_id}/title", response_model=SessionRenamedResponse)
async def rename_session(
    chat_id: str,
    body: RenameSessionBody,
    request: Request,
    user: dict = Depends(require_chat_access),
):
    """Rename a conversation from the history panel's row menu.

    ``set_title`` already existed for the Haiku auto-title path; this is the
    user-driven route to the same column. Ownership-gated like the sibling
    per-session routes (404, never 403).

    The title is stripped and length-capped here rather than in the repo: the
    auto-title path is a trusted internal caller, this one is user input. An
    all-whitespace title is a 400 rather than a silent no-op — the row would
    otherwise render as "Untitled chat" with no explanation.
    """
    _reject_restricted_principal(user, "rename a conversation")
    title = _validated_title(body.title)
    repo = _get_repo(request)
    s = repo.get_session(chat_id)
    if s is None or s.user_email != user["email"]:
        raise HTTPException(404)
    if is_topic(s):
        raise HTTPException(
            status_code=409,
            detail={
                "kind": "agent_topic",
                "hint": "Rename a topic with PATCH /api/v1/agent-threads/{id} or `agnes chat topic rename`.",
            },
        )
    repo.set_title(chat_id, title)
    # Tell every sink of the live session about the new name — the caller's
    # own tab updates from this response, a co-driver's or a second tab's
    # sidebar does not. Local-process only (see ChatManager.announce_title)
    # and never a reason to fail the rename itself.
    mgr = getattr(request.app.state, "chat_manager", None)
    if mgr is not None:
        try:
            await mgr.announce_title(chat_id)
        except Exception:
            logger.debug("rename: session_renamed broadcast failed for %s (non-fatal)", chat_id, exc_info=True)
    return {"id": chat_id, "title": title}


class FeedbackBody(BaseModel):
    turn_id: str = Field(min_length=1, max_length=64)
    verdict: Literal["up", "down"]
    comment: str | None = Field(default=None, max_length=2000)
    reasons: list[FeedbackReason] = Field(default_factory=list, max_length=4)

    @model_validator(mode="after")
    def _reasons_only_on_down(self) -> FeedbackBody:
        if self.reasons and self.verdict != "down":
            raise ValueError("reasons go with a down verdict only")
        self.reasons = list(dict.fromkeys(self.reasons))
        return self


def _feedback_repo() -> Any:
    """Resolved as a dependency: a DuckDB-backed instance answers the typed
    501 before the request body is even validated — the same pattern
    ``app/api/semantic_feedback.py::_feedback_repo`` uses for the same
    reason (A3 PG-first ratchet)."""
    from src.repositories import chat_message_feedback_repo

    return chat_message_feedback_repo()


def _is_live_participant(repo: ChatRepository, session: Any, user: dict) -> bool:
    """A live (non-left) co-drive participant of `session` — the same
    authority `chat_copresence` reads for a shared session. Deliberately
    does NOT also check ownership: callers that need to keep an explicit
    `user["email"]` owner comparison in their own body (see
    `TestEveryChatRouteRefusesARestrictedPrincipal` in
    tests/test_chat_session_as_agent.py — a route that subscripts `user`
    without first refusing a restricted principal is a tracked, not-yet-
    resolved gap, and hiding the subscript inside a helper would make the
    static ratchet think it had been fixed when it hasn't) call this
    alongside their own owner check rather than through the combined
    wrapper below. A repo that cannot answer the participants question
    (e.g. no `_participants_pg` wired) fails toward "not a participant"
    rather than a 500."""
    try:
        return any(
            p.user_email == user["email"] and p.left_at is None for p in repo.get_session_participants(session.id)
        )
    except Exception:  # noqa: BLE001 - a repo that cannot answer degrades to "not a participant", not a 500
        return False


def _is_owner_or_live_participant(repo: ChatRepository, session: Any, user: dict) -> bool:
    """Owner, or a live participant. Used where a route needs a single
    combined check and already refuses a restricted principal earlier in
    its body (e.g. `submit_feedback`) — see `_is_live_participant` above
    for routes that must keep their own literal owner comparison."""
    return session.user_email == user["email"] or _is_live_participant(repo, session, user)


@router.post("/sessions/{chat_id}/feedback", response_model=FeedbackRecorded)
def submit_feedback(
    chat_id: str,
    body: FeedbackBody,
    request: Request,
    user: dict = Depends(require_chat_access),
    feedback_repo: Any = Depends(_feedback_repo),
):
    """Thumbs up/down on one completed chat turn (LLM observability design §3.5).

    Keyed on the TURN, not the message: the client learns ``turn_id`` from the
    frames it already receives (§3.2), while the assistant row is written only
    after the frame is broadcast. One row per ``(turn_id, user_id)`` — a second
    submit for the same turn UPDATEs it rather than piling up a second opinion.
    Gated like the session's other routes (owner or a live participant, 404
    for a stranger — never 403, matching the sibling routes above), and the
    turn itself must be one of THIS session's turns (a message of the
    session carries it) — a caller-supplied ``turn_id`` from some other
    session is a 404 too, so being allowed to rate one conversation never
    lets anyone attach feedback to another's turns. The feedback repo is
    resolved as a FastAPI dependency so a DuckDB-backed instance answers
    the typed 501 before the body is even validated. Audited as
    ``chat.feedback`` with the verdict, never the comment.
    """
    _reject_restricted_principal(user, "rate an answer")
    repo = _get_repo(request)
    s = repo.get_session(chat_id)
    if s is None or not _is_owner_or_live_participant(repo, s, user):
        raise HTTPException(404)
    if not repo.has_turn(chat_id, body.turn_id):
        raise HTTPException(404, detail="turn not found in this session")
    comment = (body.comment or "").strip() or None
    from app.switches import switch_value

    reasons = body.reasons if switch_value("quick_choices") else []
    row = feedback_repo.upsert(
        session_id=chat_id,
        turn_id=body.turn_id,
        user_id=user["id"],
        verdict=body.verdict,
        comment=comment,
        reasons=reasons,
        message_id=None,
    )
    write_audit(
        user_email=user["email"],
        action="chat.feedback",
        details={"session_id": chat_id, "turn_id": body.turn_id, "verdict": body.verdict, "reasons": reasons},
    )
    product_events.record(
        "chat.answer_rated",
        actor=user,
        object_id=chat_id,
        source_ref=("chat_feedback", str(row["id"])),
        upsert=True,
        attrs={"verdict": body.verdict, "turn_id": body.turn_id},
    )
    logger.info(
        "chat feedback",
        extra={
            "event": "chat_feedback",
            "session_id": chat_id,
            "turn_id": body.turn_id,
            "verdict": body.verdict,
            "has_comment": comment is not None,
            "reasons": reasons,
        },
    )
    # Parent the feedback span under the turn's own span context when the
    # turn record is still the one this feedback is about — a stale/rotated
    # record (the next turn already overwrote it) degrades to a root span
    # rather than mislinking to the wrong turn.
    turn = read_turn(chat_id)
    parent = _otel.remote_parent_context(turn.trace_id, turn.span_id) if turn and turn.turn_id == body.turn_id else None
    _otel.emit_feedback_span(
        session_id=chat_id,
        turn_id=body.turn_id,
        user_id=user["id"],
        verdict=body.verdict,
        has_comment=comment is not None,
        parent_context=parent,
    )
    return {
        "id": row["id"],
        "turn_id": body.turn_id,
        "verdict": body.verdict,
        "comment": comment,
        "reasons": reasons,
        "updated_at": row.get("updated_at"),
    }


@router.get("/sessions/{chat_id}/cost", response_model=ChatCost)
def session_cost(
    chat_id: str,
    request: Request,
    window: str = "all",
    user: dict = Depends(require_chat_access),
):
    """A conversation's own owner can see roughly what it has cost so far —
    self-service TEAG-28: the measured chat-cost readout used to be
    admin-only (``GET /api/admin/telemetry/chat-cost``), leaving a user with
    no way to gauge whether their own ongoing/long-term use is worth its
    cost.

    Reuses the SAME pricing/aggregation builder that route uses
    (``src/chat_cost.py::build_payload``) narrowed with the new
    ``session_id`` filter on ``ChatRepository.cost_breakdown`` — never a
    second, independently-computed cost figure for the same tokens.

    Ownership-gated like the sibling per-session routes (pin/rename/archive):
    404, never 403, when the session doesn't exist or belongs to someone
    else, so this can't be used to probe for other users' session ids or
    spend. Unlike ``feedback``, a live co-drive participant is NOT granted
    access here — a conversation's spend is the owner's business, not
    something rating an answer implies visibility into.

    ``window`` defaults to ``all`` (the whole session's lifetime, the
    question this route exists to answer) rather than the admin route's
    ``7d`` default, but accepts the same ``1d``/``7d``/``30d``/``all``
    vocabulary to narrow a long-running session to its recent activity.

    Postgres-only, like the admin route: a DuckDB-backed instance's
    ``cost_breakdown`` raises ``RequiresPostgresBackend``, which the
    app-wide handler turns into a typed ``501`` — never cache-blind zeros.
    """
    _reject_restricted_principal(user, "view a conversation's cost")
    try:
        since = window_since(window)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    repo = _get_repo(request)
    s = repo.get_session(chat_id)
    if s is None or s.user_email != user["email"]:
        raise HTTPException(404)
    # Uncapped, deliberately: this is ONE conversation's total, and the cap
    # is applied after `GROUP BY (session, model)`, so a session that has run
    # on more models than the cap would report a total missing its oldest ones
    # with nothing saying so (Devin review). `session_id` is what bounds the
    # result — a conversation's models, not its messages.
    rows = repo.cost_breakdown(session_id=chat_id, since=since, limit=None)
    return build_chat_cost_payload(rows, window=window, since=since)


class NextActionAcceptBody(BaseModel):
    turn_id: str = Field(min_length=1, max_length=64)
    text: str = Field(min_length=1, max_length=TEXT_MAX_CHARS)
    source: Literal["model"]
    item_id: str | None = Field(default=None, max_length=64)
    edited: bool


def _next_actions_pg_gate() -> None:
    """Resolved as a dependency so a DuckDB-backed instance answers the typed
    501 before the body is validated (the feedback route's pattern). The
    signal keys on ``turn_id``, a Postgres-only column — on the frozen
    backend no turn can be named, so nothing could be recorded honestly."""
    if not use_pg():
        raise RequiresPostgresBackend("next-action telemetry")


def _assistant_message_for_turn_or_404(repo: ChatRepository, chat_id: str, turn_id: str):
    if not repo.has_turn(chat_id, turn_id):
        raise HTTPException(404, detail="turn not found in this session")
    m = repo.assistant_message_for_turn(chat_id, turn_id)
    if m is None:
        raise HTTPException(404, detail="turn has no assistant message")
    return m


@router.post("/sessions/{chat_id}/next-actions/accept", response_model=NextActionRecorded)
def accept_next_action(
    chat_id: str,
    body: NextActionAcceptBody,
    request: Request,
    user: dict = Depends(require_chat_access),
    _pg: None = Depends(_next_actions_pg_gate),
):
    """A reader sent a suggested follow-up (spec 2026-09-16 §1.2).

    Gated like feedback: owner or live participant, 404 for a stranger, and the
    turn must be one of THIS session's. The text is verified against what the
    turn actually offered — the assistant message's own ``next_actions`` lines
    — and refused otherwise, so a client cannot record an arbitrary sentence.
    Records one ``chat.next_action.accept`` usage event; never audited
    (telemetry), never the reader's own words (only ``edited``).
    """
    _reject_restricted_principal(user, "record a suggestion")
    repo = _get_repo(request)
    s = repo.get_session(chat_id)
    if s is None or not _is_owner_or_live_participant(repo, s, user):
        raise HTTPException(404)
    message = _assistant_message_for_turn_or_404(repo, chat_id, body.turn_id)
    key = normalize_suggestion(body.text)
    canonical = next(
        (text for text in extract_next_actions(message.content or "") if normalize_suggestion(text) == key),
        None,
    )
    if canonical is None:
        raise HTTPException(
            400,
            detail={"code": "next_action_unknown", "message": "that suggestion was not offered under this turn"},
        )
    props = {
        "session_id": chat_id,
        "turn_id": body.turn_id,
        "text": canonical,
        "source": body.source,
        "item_id": None,
        "edited": body.edited,
        "surface": "web",
    }
    try:
        usage_repo().emit_server_event(
            event_type="chat.next_action.accept", user_id=user.get("id"), username=user.get("email") or "", props=props
        )
    except Exception:  # noqa: BLE001 - telemetry must never fail a send
        logger.warning("usage_events emit failed for chat.next_action.accept (session %s)", chat_id)
        return {"recorded": False}
    return {"recorded": True}


#: The one `409 not_archived` body the permanent-delete route answers with
#: — from its early check AND from the conditional delete that actually
#: enforces the rule, so a caller cannot tell (or need to tell) which of the
#: two refused.
def _teardown_failed(reason: str, *, operation: str) -> HTTPException:
    """The one `409 teardown_failed` both lifecycle routes answer with.

    `operation` only shapes the sentence; `reason` is the machine field an
    operator reads (`coordination_unavailable` says "your Redis", not "a
    stuck sandbox").

    Deliberately NOT named `action=`: `tests/test_audit_catalog.py` scans
    every file that emits audit for `action="<literal>"` and requires each
    one to be registered in `src/audit_events.py`'s CATALOG. These strings
    are prose for a refusal message, not audit actions, and registering them
    to quiet the scanner would put fiction in the catalog."""
    return HTTPException(
        409,
        detail={
            "error": "teardown_failed",
            "reason": reason,
            "message": (
                f"This conversation's sandbox could not be stopped, so it was not {operation}. Try again in a moment."
            ),
        },
    )


_NOT_ARCHIVED_DETAIL = {
    "error": "not_archived",
    "message": "Archive this conversation before deleting it permanently.",
}


#: How long the API role waits for the owning gateway to confirm a forwarded
#: teardown — the owner releases the routing lease as part of its own kill,
#: so the lease disappearing IS the confirmation. Bounded: a permanent delete
#: is a foreground request, and an owner that has not answered in this long
#: is better reported as "could not confirm" (retryable) than waited on.
_FORWARDED_KILL_CONFIRM_SECONDS = 5.0
_FORWARDED_KILL_POLL_SECONDS = 0.1


def _has_allocated_sandbox(request: Request, chat_id: str) -> bool:
    """Whether the conversation's row still points at a sandbox.

    The row is where a PAUSED sandbox is recorded (`sandbox_id`, written by
    `ChatRepository.set_sandbox_ref` and cleared only by a real teardown);
    it is also the only thing the paused-TTL sweep can find it by."""
    try:
        session = _get_repo(request).get_session(chat_id)
    except Exception:
        logger.exception("sandbox-ref lookup failed for %s", chat_id)
        return True  # unknown is not "none" — the caller refuses on it
    return bool(session is not None and getattr(session, "sandbox_id", None))


#: `_session_owner`'s three answers. `UNKNOWN` is NOT `LOCAL`: a permanent
#: delete that read a coordination outage as "nobody owns this" would remove
#: the only row tracking a sandbox that may still be running on another
#: gateway (Devin Review on #2529, round 18).
_OWNER_LOCAL = "local"
_OWNER_ELSEWHERE = "elsewhere"
_OWNER_UNKNOWN = "unknown"


def _session_owner(chat_id: str) -> tuple[str | None, str]:
    """`(owner_gateway_id, state)` for `chat_id`.

    * `_OWNER_ELSEWHERE` — a DIFFERENT live gateway holds the routing lease.
    * `_OWNER_LOCAL` — this process holds it, or nobody does on a
      deployment that HAS coordination (so "nobody" is a real answer), or
      the deployment has no coordination configured at all — the
      single-process shape, where this process is the only one there is.
    * `_OWNER_UNKNOWN` — coordination IS configured but could not answer.
      Nothing may be concluded about a remote sandbox from that.

    The single-process case is decided from CONFIG
    (`resolve_backend_name() == "memory"`), never from a failed call: a
    failed call on a configured backend is exactly the case that must not
    be mistaken for "there is no backend".
    """
    from app.chat import routing
    from app.coordination.factory import resolve_backend_name

    try:
        state = routing.owner_state(chat_id)
    except Exception:
        logger.exception("routing lookup failed for %s", chat_id)
        state = None
    if state is None or not state.resolved:
        try:
            single_process = resolve_backend_name() == "memory"
        except Exception:
            logger.exception("coordination backend name could not be resolved")
            single_process = False
        return None, _OWNER_LOCAL if single_process else _OWNER_UNKNOWN
    if state.owner is None:
        return None, _OWNER_LOCAL
    try:
        this_gw = routing.this_gateway_id()
    except Exception:
        logger.exception("gateway id lookup failed while resolving the owner of %s", chat_id)
        return state.owner, _OWNER_UNKNOWN
    return state.owner, _OWNER_LOCAL if state.owner == this_gw else _OWNER_ELSEWHERE


async def _forward_kill_to_owner(chat_id: str, *, reason: str, confirm: bool) -> bool:
    """Tear `chat_id` down on the gateway that actually owns it.

    The API role has no `chat_manager` at all — sandboxes live in the
    gateway process — so "there is no manager here" is NOT "there is nothing
    running" (Devin Review on #2529, round 15: the permanent delete read the
    missing local manager as a successful teardown and removed the only row
    pointing at a sandbox the gateway still owned).

    This is the same cross-process path `ChatManager.kill` takes when the
    kill lands on a non-owning replica — `routing.owner_of` plus an inbound
    `control:kill`, which the owner's consumer executes as its own local
    kill — reached directly because there is no manager here to route it.

    Returns whether the sandbox is known to be gone:

    * no owner (no lease, or no coordination backend at all) → ``True``:
      nothing holds this conversation, which is also what a single-process
      deployment looks like;
    * `confirm=False` (ARCHIVE) → ``True`` once the command is published:
      the row survives, so a sandbox left behind stays discoverable through
      it and the next archive/delete retries;
    * `confirm=True` (PERMANENT DELETE) → only once the owner has
      ACKNOWLEDGED the teardown (`inbound.publish_kill_ack`, written after
      its kill has actually run). A publish that fails, an ack that reports
      failure, and no ack within `_FORWARDED_KILL_CONFIRM_SECONDS` all
      answer ``False``.

      Deliberately NOT the routing lease (Devin Review on #2529, round 17):
      `ChatManager._kill_locked` releases it BEFORE destroying the sandbox,
      so its disappearance says the kill STARTED, not that it finished.
    """
    import asyncio

    from app.chat import inbound

    owner, state = await asyncio.to_thread(_session_owner, chat_id)
    if state == _OWNER_UNKNOWN:
        # Ownership could not be determined, so neither can the fate of any
        # sandbox: say so instead of guessing either way.
        return False
    if state != _OWNER_ELSEWHERE:
        # Nobody else is running it — no lease on a deployment that has
        # coordination, this process holds it, or there is no coordination
        # at all. A caller with a local manager has already used it; one
        # without has nothing left to reach.
        return True
    # One id per REQUEST: the owner echoes it with the result, so two
    # lifecycle requests for the same conversation cannot read each other's
    # answer (Devin Review on #2529, round 20).
    op_id = inbound.new_kill_op_id()
    try:
        await inbound.publish_control(chat_id, "kill", reason=reason, extra={"op_id": op_id})
    except Exception:
        logger.warning("forwarded kill for %s (owner %s) could not be published", chat_id, owner, exc_info=True)
        return False
    if not confirm:
        return True
    deadline = asyncio.get_running_loop().time() + _FORWARDED_KILL_CONFIRM_SECONDS
    try:
        while True:
            ack = await asyncio.to_thread(inbound.read_kill_ack, chat_id, op_id)
            if ack is not None:
                if ack.get("ok"):
                    return True
                logger.warning(
                    "owner %s reported a failed teardown for %s: %s",
                    owner,
                    chat_id,
                    ack.get("reason") or "no reason",
                )
                return False
            if asyncio.get_running_loop().time() >= deadline:
                logger.warning("forwarded kill for %s not acknowledged by owner %s within the wait", chat_id, owner)
                return False
            await asyncio.sleep(_FORWARDED_KILL_POLL_SECONDS)
    finally:
        await asyncio.to_thread(inbound.clear_kill_ack, chat_id, op_id)


async def _kill_quietly(request: Request, chat_id: str, *, reason: str, confirm: bool = False) -> tuple[bool, str]:
    """Stop a session's sandbox, without raising.

    Archiving is BOOKKEEPING on a row; stopping the runner is tidying up
    after it. So a kill that throws must not turn "archive this
    conversation" into a 503. ``_get_manager`` is the right guard for the
    endpoints that need a live sandbox to do their job at all; archiving
    does not.

    OWNERSHIP decides the path, not the presence of a local manager (Devin
    Review on #2529, rounds 15 and 16). A session another gateway owns is
    torn down THERE, and this replica can only know it happened by watching
    that gateway release the routing lease — whether or not a manager
    happens to exist here. `ChatManager.kill` forwards such a kill too, but
    it swallows a failed forward (teardown is best-effort inside the
    manager), so its `None` return says nothing about the remote sandbox;
    trusting it is how a row got deleted while the sandbox kept running.

    So: locally owned (or nobody else holding it) uses the local manager and
    its result; owned elsewhere — with or without a local manager — goes
    through `_forward_kill_to_owner`, the one confirm path. `confirm` says
    whether the caller NEEDS that confirmation: the permanent delete does,
    because it is about to remove the only handle on the sandbox; archive
    does not, because its row survives.

    Returns `(the sandbox is known to be gone, why not)` — the second value
    is a machine reason for the caller's refusal body, empty on success.
    """
    import asyncio

    mgr = getattr(request.app.state, "chat_manager", None)
    _owner, state = await asyncio.to_thread(_session_owner, chat_id)
    if confirm and state != _OWNER_ELSEWHERE:
        # A lease marks an ACTIVELY ROUTED session. A PAUSED one has no
        # lease and still holds its sandbox, recorded on the row — and the
        # paused-TTL sweep that would reclaim it walks rows, so deleting the
        # row loses the allocation for good (Devin Review on #2529, round
        # 20). "No lease" is therefore not "no sandbox": it has to be
        # checked, and only a process with a manager can destroy one.
        allocated = await asyncio.to_thread(_has_allocated_sandbox, request, chat_id)
        if allocated and mgr is None:
            # Nothing addresses a lease-less sandbox: no owner to forward to
            # and no provider here to destroy it.
            return False, "sandbox_owner_unknown"
        if allocated and not await mgr.release_allocated_sandbox(chat_id):
            return False, "sandbox_teardown_failed"
    if state == _OWNER_UNKNOWN:
        # Coordination is configured and did not answer. A permanent delete
        # must refuse — it cannot tell whether a sandbox is running on
        # another gateway. ARCHIVE keeps its row either way, so it does what
        # it can locally and moves on.
        if confirm:
            return False, "coordination_unavailable"
        if mgr is None:
            return True, ""
    elif mgr is None or state == _OWNER_ELSEWHERE:
        ok = await _forward_kill_to_owner(chat_id, reason=reason, confirm=confirm)
        return ok, "" if ok else "remote_teardown_unconfirmed"
    try:
        await mgr.kill(chat_id, reason=reason)
    except Exception:
        logger.exception("kill on %s failed for %s", reason, chat_id)
        return False, "kill_failed"
    return True, ""


class ArchiveSessionBody(BaseModel):
    archived: bool


class SessionArchivedResponse(BaseModel):
    """``PUT /api/chat/sessions/{chat_id}/archived``: the session's new
    lifecycle state — the Chats page's Archive/Restore action."""

    id: str
    archived: bool


@router.put("/sessions/{chat_id}/archived", response_model=SessionArchivedResponse)
async def set_session_archived(
    chat_id: str,
    body: ArchiveSessionBody,
    request: Request,
    user: dict = Depends(require_chat_access),
):
    """Archive or restore a conversation from the Chats page (/chats).

    ``DELETE /sessions/{chat_id}`` has always been a soft delete (it flips
    ``archived`` and kills the sandbox), but nothing listed archived rows, so
    the state had no name in the UI and no way back. This is the explicit,
    two-directional route: ``{"archived": true}`` archives (killing the sandbox
    exactly as the DELETE path does — an archived conversation must not keep a
    sandbox warm), ``{"archived": false}`` restores.

    Ownership-gated like every sibling per-session route: 404, never 403, so the
    endpoint cannot be used to probe for other users' session ids. Idempotent in
    both directions.
    """
    _reject_restricted_principal(user, "archive a conversation")
    repo = _get_repo(request)
    s = repo.get_session(chat_id)
    if s is None or s.user_email != user["email"]:
        raise HTTPException(404)
    if is_topic(s):
        from app.api.agent_topics import close_topic_for, reopen_topic_for

        if body.archived:
            await asyncio.to_thread(close_topic_for, request, chat_id)
        else:
            await asyncio.to_thread(reopen_topic_for, chat_id)
        log_safe(
            user_id=user["id"],
            action="chat.session.archive",
            resource=f"session:{chat_id}",
            params={"archived": body.archived},
        )
        return {"id": chat_id, "archived": body.archived}
    if body.archived:
        refuse_agent_thread(s)
        # Archiving is not a teardown PROMISE, but it must not hide a live
        # sandbox: an archived conversation leaves the normal history, so a
        # runner that survived it is attached to something nobody looks at
        # (Devin Review on #2529, round 19). This REVERSES round 15's
        # fire-and-forget archive — the row surviving is not enough when the
        # row is exactly what stops being visible — so archive now waits for
        # the same confirmation the permanent delete does, and refuses
        # rather than hiding the conversation.
        torn_down, why = await _kill_quietly(request, chat_id, reason="user_archive", confirm=True)
        if not torn_down:
            raise _teardown_failed(why, operation="archived")
        repo.archive_session(chat_id)
        # F4 (audit-full-coverage plan, Task 8): direct safety net alongside
        # the kill()-path finalize hook above — best-effort, never blocks
        # the archive response.
        try:
            from app.chat.session_export import export_chat_session_jsonl

            export_chat_session_jsonl(chat_id)
        except Exception:
            logger.exception("chat session export failed on archive for %s", chat_id)
    else:
        repo.restore_session(chat_id)
    log_safe(
        user_id=user["id"],
        action="chat.session.archive",
        resource=f"session:{chat_id}",
        params={"archived": body.archived},
    )
    return {"id": chat_id, "archived": body.archived}


def fence_runs_before_teardown(session_ids: list[str], *, user_id: str | None = None) -> None:
    from src.repositories import agent_runs_repo

    try:
        agent_runs_repo().fence_sessions(session_ids, user_id=user_id)
    except RequiresPostgresBackend:
        return
    except Exception:
        logger.exception("purge: could not stop the runs of %s / user %s before teardown", session_ids, user_id)
        raise HTTPException(
            status_code=503,
            detail={"code": "run_fence_unavailable", "message": "the running agents could not be stopped; retry"},
        ) from None


async def tear_down_for_purge(request: Request, chat_id: str) -> tuple[bool, str]:
    return await _kill_quietly(request, chat_id, reason=PERMANENT_DELETE_KILL_REASON, confirm=True)


@router.delete("/sessions/{chat_id}/permanent", status_code=204)
async def delete_session_permanently(
    chat_id: str,
    request: Request,
    require_archived: bool = False,
    user: dict = Depends(require_chat_access),
):
    """Permanently delete a conversation and its messages.

    The counterpart to the reversible archive above: with Archive a named state
    the Chats page can list and undo, Delete has to mean the row is gone. The
    plain ``DELETE /sessions/{chat_id}`` keeps its long-standing soft-archive
    behavior — every existing caller (the chat page and rail row menus) is
    unchanged.

    Same ownership gate (404, never 403) and the same sandbox kill first: the
    row is about to go, so a runner still holding it would be orphaned.

    ``require_archived=true`` is a server-side PRECONDITION for a caller whose
    own product rule is "permanent delete only from the archived view" — today
    `agnes chat sessions delete --permanent` (spec §5.3). The route re-reads
    the row and refuses with a typed ``409 not_archived`` when it is live, so
    the rule survives the window between the caller's own check and this
    request (Devin Review on #2529: a concurrent unarchive used to make a
    client-side check meaningless). It is opt-in rather than unconditional
    because the web `/chats` page deliberately offers permanent delete on LIVE
    rows too (`app/web/static/js/chats_page.js::destroy`, behind its own
    danger confirmation) — enforcing archived-only for every caller would
    remove a shipped, intentional flow rather than close a hole.
    """
    _reject_restricted_principal(user, "delete a conversation")
    repo = _get_repo(request)
    s = repo.get_session(chat_id)
    if s is None or s.user_email != user["email"]:
        raise HTTPException(404)
    refuse_agent_thread(s)
    if require_archived and not getattr(s, "archived", False):
        # The early, friendly refusal. NOT the enforcement — that is the
        # `require_archived=` on the delete below, which decides the
        # condition inside the statement.
        raise HTTPException(409, detail=dict(_NOT_ARCHIVED_DETAIL))
    await asyncio.to_thread(fence_runs_before_teardown, [chat_id])
    # A teardown that FAILED must not be followed by deleting the row
    # (Devin Review on #2529, round 10): the session row is the only handle
    # an operator has on a sandbox that is still running, so deleting it
    # turns a retryable failure into an orphan nobody can find. The caller
    # gets a typed, retryable refusal instead of a silent half-delete.
    torn_down, why = await _kill_quietly(request, chat_id, reason=PERMANENT_DELETE_KILL_REASON, confirm=True)
    if not torn_down:
        raise _teardown_failed(why, operation="deleted")
    if not repo.hard_delete_session(chat_id, require_archived=require_archived):
        # The row was archived when we looked and is not any more: a restore
        # landed during the teardown above. The delete refused itself.
        raise HTTPException(409, detail=dict(_NOT_ARCHIVED_DETAIL))
    report = PurgeReport()
    try:
        report = await asyncio.to_thread(purge_chat_sessions, [chat_id], user["id"])
    except Exception:
        logger.exception("permanent delete: purging what was derived from %s failed", chat_id)
        report.failed.append("session_purge")
    log_safe(
        user_id=user["id"],
        action="chat.session.delete",
        resource=f"session:{chat_id}",
        params=report.as_params(),
        result="error" if report.failed else "success",
    )


def _chat_config_for_delivery(request: Request):
    cfg = getattr(request.app.state, "chat_config", None)
    if cfg is not None:
        return cfg
    from app.chat.config import load_chat_config
    from app.secrets import _state_dir

    return load_chat_config(_state_dir() / "instance.yaml")


@router.get("/skills", response_model=ChatSkillsCatalog)
async def list_skills(
    request: Request,
    user: dict = Depends(require_chat_access),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Server-normalized skills + commands catalog for the composer's slash menu.

    ``{"skills": [{name, description, source}], "commands": [{name, description}]}``.

    Two sources are merged server-side (see ``app.chat.skills_catalog`` for the
    full rationale): skills shipped in the bundled chat workspace template
    (``source="bundled"``) and the caller's RBAC-filtered marketplace/store
    plugin skills (``source="marketplace"``) — the same set that is materialized
    into the session's project scope, by ``app/chat/workdir.py`` (docker)
    or by the workspace archive ``app/api/kai.py`` serves (kai-agent). **Shadowing**: when a skill name is
    present in both sources, the marketplace entry wins (it is the more
    user-specific grant). Either source failing to list degrades non-fatally —
    a warning is logged and the other source's skills still come back.

    Names are bare ``/<skill-name>`` tokens on every delivery path, never
    ``<plugin>:<skill>`` — verified against the sandboxed CLI's own command
    list, see the ``app.chat.skills_catalog`` module docstring.

    ``commands`` carries the slash commands the caller's stack plugins ship
    (``commands/*.md``). Their token, unlike a skill's, depends on how the
    plugin was delivered — ``/<plugin>:<command>`` where Agnes installed a real
    plugin (docker, and the Copilot engine, where Agnes expands the command
    itself), ``/<command>`` where it could only flatten the plugin into project
    files (kai-agent). ``list_marketplace_commands`` documents the
    CLI handshake that table was verified against. Plugin AGENTS are delivered
    but deliberately not listed: they are dispatched by the Task tool, not by a
    slash command.
    """
    delivery = marketplace_delivery(_chat_config_for_delivery(request))
    return {
        "skills": merged_skills(BUNDLED_TEMPLATE_DIR, conn, user, delivery=delivery),
        "commands": builtin_commands() + merged_commands(conn, user, delivery=delivery),
    }


@router.get("/suggestions", response_model=ChatSuggestions)
async def get_suggestions(
    request: Request,
    user: dict = Depends(require_chat_access),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """The caller's "Suggested for you" list (spec §5.4).

    Ports the selection ``chat_dashboard.js`` used to do client-side to
    ``app.chat.suggestions.build_suggestions`` — see that module's docstring
    for the full selection rule. Never cached across users: the snapshot it
    selects on (``_chat_capability_snapshot``) is the caller's own
    RBAC-scoped table count, computed fresh on every call.
    """
    _reject_restricted_principal(user, "read suggested actions")
    from app.auth_context import build_auth_context
    from app.chat.suggestions import build_suggestions
    from app.web.chrome_state import chat_capability_snapshot

    auth = build_auth_context(user, request=request, conn=conn)
    return build_suggestions(auth, chat_capability_snapshot(conn, user))


@router.get("/landing", response_model=ChatLanding)
def get_landing(
    request: Request,
    preview: str | None = Query(
        None, description="Local-dev render preview (member, empty, newcomer); inert elsewhere."
    ),
    user: dict = Depends(require_chat_access),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """The chat's empty state for the caller, keyed per agent slug (`__default__` is the plain chat)."""
    del preview
    _reject_restricted_principal(user, "read the chat landing")
    from app.web.chrome_state import chat_landing
    from src.request_memo import request_memo

    with request_memo():
        return chat_landing(request, user, conn)


class JourneyUpdateBody(BaseModel):
    """Partial update — every field optional; only the ones present change."""

    first_asked: bool | None = None
    stack_setup_done: bool | None = None
    explored_stack: bool | None = None
    catalog_discovered: bool | None = None
    use_anywhere: bool | None = None
    agent_created: bool | None = None
    onboarded: bool | None = None
    successful_answers: int | None = Field(default=None, ge=0, le=MAX_INT4)


@router.get("/journey", response_model=JourneyState)
def get_journey(
    user: dict = Depends(require_chat_access),
):
    """Return the caller's own onboarding journey state (self-scoped —
    the RBAC gate is the chat-access resource; there is no cross-user
    read/write here since the repo call is always keyed off the caller's
    own ``user["id"]``)."""
    _reject_restricted_principal(user, "read an onboarding journey")
    return user_journey_repo().get(user["id"])


_JOURNEY_UPDATES = asyncio.Lock()


def _update_journey_state(user_id: str, fields: dict[str, bool | int]) -> dict[str, bool | int]:
    return user_journey_repo().update(user_id, **fields)


@router.put("/journey", response_model=JourneyState)
async def update_journey(
    body: JourneyUpdateBody,
    user: dict = Depends(require_chat_access),
):
    fields = {k: v for k, v in body.model_dump().items() if v is not None}
    _reject_restricted_principal(user, "update an onboarding journey")
    async with _JOURNEY_UPDATES:
        return await asyncio.to_thread(_update_journey_state, user["id"], fields)


def _ticket_role(request: Request, chat_id: str, user: dict) -> Literal["owner", "participant", "revoked"]:
    repo = _get_repo(request)
    s = repo.get_session(chat_id)
    is_participant = s is not None and s.user_email != user["email"] and _is_live_participant(repo, s, user)
    if s is None or (s.user_email != user["email"] and not is_participant):
        raise HTTPException(404)
    if is_agent_thread(s) and not main_conversation_runnable(s):
        return "revoked"
    return "participant" if is_participant else "owner"


def _issue_session_ticket(chat_id: str, user_email: str, user_id: str, by_person: bool, by_agent: bool) -> str:
    ticket = _issue_ticket(chat_id, user_email, by_person=by_person, by_agent=by_agent)
    log_safe(user_id=user_id, action="chat.session.ticket", resource=f"session:{chat_id}")
    return ticket


def _ticket_turn_state(request: Request, chat_id: str, turn_ids: str | None) -> tuple[TurnStatus, TurnSnapshot | None]:
    mgr = getattr(request.app.state, "chat_manager", None)
    return turn_status(mgr, _get_repo(request), chat_id), turn_snapshot(chat_id, _parse_turn_ids(turn_ids))


@router.post(
    "/sessions/{chat_id}/ticket",
    status_code=201,
    response_model=ReissuedTicket,
    response_model_exclude_unset=True,
)
async def reissue_ticket(
    chat_id: str,
    request: Request,
    turn_ids: str | None = Header(default=None, alias="X-Turn-Ids", max_length=1024),
    user: dict = Depends(require_chat_access),
):
    """Mint a fresh WS ticket for an EXISTING session.

    POST /api/chat/sessions creates a new session every time. When the user
    clicks an old conversation in the sidebar after their WS dropped, the
    frontend needs a way to re-attach to the SAME chat_id (so history
    context continues, message threading is preserved) rather than start
    a new one. This endpoint is that path: 404 if the session doesn't
    exist or the caller is neither its owner nor a live co-drive
    participant, otherwise the same ticket+url shape that ``create_session``
    returns.

    A live PARTICIPANT (invited via ``POST /api/chat/{id}/invite``, never the
    owner) gets a ``ws_url`` pointing at the participant join route
    (``/sessions/{id}/join``) rather than the owner's primary stream
    (``/sessions/{id}/stream``) — ``ws_join`` is the one path that calls
    ``add_sink`` and fans a joiner's frames in alongside the owner's, while
    ``ws_stream`` calls ``attach`` and assumes the single primary driver.
    This is the ONLY session-open path the web client actually calls (see
    ``openSession()`` in chat.js) — before this, a collaborator who followed
    the working-looking "Shared with me" link on ``/chats`` (built from the
    exact same ``chat_id``, see ``_chats_rows``) 404'd here on every open,
    even though the co-drive backend (invite/join-ticket/leave/fork) already
    supported them end to end.
    """
    refuse_driving_another_session(request, user, chat_id)
    role = await asyncio.to_thread(_ticket_role, request, chat_id, user)
    if role == "revoked":
        revoked_mgr = getattr(request.app.state, "chat_manager", None)
        if revoked_mgr is not None:
            await revoked_mgr.evict_main_conversation_sinks(chat_id)
        raise HTTPException(404)
    ticket = await asyncio.to_thread(
        _issue_session_ticket,
        chat_id,
        user["email"],
        user["id"],
        is_person_credential(request, user),
        is_agent_credential(request, user),
    )
    status, turns = await asyncio.to_thread(_ticket_turn_state, request, chat_id, turn_ids)
    ws_path = "join" if role == "participant" else "stream"
    return {
        "id": chat_id,
        "ws_ticket": ticket,
        "ws_url": f"/api/chat/sessions/{chat_id}/{ws_path}?ticket={ticket}",
        "turn_in_flight": status.state == "running",
        "turn_status": _turn_status_response(status, turns).model_dump(exclude_unset=True),
    }


@router.get("/sessions/{chat_id}/status", response_model=TurnStatusResponse, response_model_exclude_unset=True)
async def get_turn_status(
    chat_id: str,
    request: Request,
    turn_ids: str | None = Query(default=None, max_length=1024),
    user: dict = Depends(require_chat_access),
) -> TurnStatusResponse:
    """Best-effort "is an answer still running" for one conversation, polled
    by a page that has no live socket (a reload mid-answer). Read-only; the
    owner or a live co-drive participant only, anyone else a uniform 404.
    `turn_ids` (comma separated, at most 20) asks for those tracked turns
    whatever their state, so a page learns how a turn it showed ended."""
    _hide_restricted_principal(user)
    wanted = _parse_turn_ids(turn_ids)
    repo = _get_repo(request)
    s = repo.get_session(chat_id)
    if s is None or (s.user_email != user["email"] and not _is_live_participant(repo, s, user)):
        raise HTTPException(404)
    if session_audience.hidden_under_view_as(s, user):
        raise HTTPException(404)
    mgr = getattr(request.app.state, "chat_manager", None)
    status = await asyncio.to_thread(turn_status, mgr, repo, chat_id)
    turns = await asyncio.to_thread(turn_snapshot, chat_id, wanted)
    return _turn_status_response(status, turns)


_MAX_STOP_TURN_IDS = 8
_MAX_STOP_TURN_ID_LENGTH = 128


class TurnCancelBody(BaseModel):
    turn_ids: list[Annotated[str, Field(min_length=1, max_length=_MAX_STOP_TURN_ID_LENGTH)]] = Field(
        default_factory=list, max_length=_MAX_STOP_TURN_IDS
    )


class TurnCancelItem(BaseModel):
    turn_id: str
    state: Literal["requested", "stopped", "finished", "unconfirmed", "not_found"]
    signal: str | None = None


class TurnCancelResponse(BaseModel):
    turns: list[TurnCancelItem]
    durable: bool
    poll_url: str
    signal: str | None = None


def _signal_only_cancel(chat_id: str, turn_ids: list[str]) -> list[dict[str, Any]]:
    decisions: list[dict[str, Any]] = []
    for turn_id in dict.fromkeys(turn_ids):
        try:
            signal = agent_run_cancel.signal_run(chat_id, turn_id, "")
        except Exception:
            logger.warning("chat %s: the stop signal for turn %s could not be sent", chat_id, turn_id, exc_info=True)
            signal = agent_run_cancel.SIGNAL_PENDING_RETRY
        decisions.append({"turn_id": turn_id, "state": "requested", "signal": signal})
    return decisions


def _signal_running_turn(chat_id: str) -> str:
    try:
        return agent_run_cancel.signal_run(chat_id, None, "", running_only=True)
    except Exception:
        logger.warning("chat %s: the stop signal for the running turn could not be sent", chat_id, exc_info=True)
        return agent_run_cancel.SIGNAL_PENDING_RETRY


def _conversation_tracked(chat_id: str) -> bool:
    snapshot = turn_snapshot(chat_id, [])
    return snapshot is not None and snapshot.tracked


def _request_socket_turn_cancel(repo: ChatRepository, chat_id: str, user_email: str) -> list[dict[str, Any]] | None:
    from src.repositories import users_repo

    snapshot = turn_snapshot(chat_id, [])
    if snapshot is None or not snapshot.tracked:
        return None
    session = repo.get_session(chat_id)
    user = users_repo().get_by_email_ci(user_email)
    if session is None or user is None or not _is_owner_or_live_participant(repo, session, user):
        return []
    if session_audience.hidden_under_view_as(session, user):
        return []
    turn_ids = [row["turn_id"] for row in snapshot.records if row["state"] == "running"]
    if not turn_ids:
        return []
    decisions = agent_run_cancel.request_turn_cancel(chat_id, turn_ids, str(user["id"]))
    log_safe(
        user_id=str(user["id"]),
        action="chat.turn.cancel",
        resource=f"session:{chat_id}",
        params={"turn_ids": turn_ids, "states": [item["state"] for item in decisions]},
    )
    return decisions


async def _cancel_on_socket(ws: WebSocket, mgr: ChatManager, chat_id: str, user_email: str) -> str:
    if durable_turns_enabled():
        decisions = await asyncio.to_thread(_request_socket_turn_cancel, ws.app.state.chat_repo, chat_id, user_email)
        if decisions is not None:
            if not decisions:
                return "not_running"
            return {
                agent_run_cancel.SIGNAL_DELIVERED: "delivered",
                agent_run_cancel.SIGNAL_FORWARDED: "published",
                "turn_changed": "turn_changed",
                "not_running": "not_running",
            }.get(str(decisions[0].get("signal") or ""), "no_runner")
    return await mgr.cancel(chat_id, running_only=True)


@router.post("/sessions/{chat_id}/turns/cancel", response_model=TurnCancelResponse)
async def cancel_turns(
    chat_id: str,
    body: TurnCancelBody,
    request: Request,
    response: Response,
    user: dict = Depends(require_chat_access),
) -> TurnCancelResponse:
    """Ask the server to stop the given turns of one conversation. Works without
    a live socket: the request is recorded, the executing turn is signalled and,
    if it does not stop, its sandbox is torn down. A turn reports `requested`
    until its execution is proven over, and only then `stopped`; `finished`
    means it had already ended with proof. Owner or live co-drive participant
    only, anyone else (and any restricted principal) a uniform 404; a turn id
    that does not belong to this conversation is `not_found`. An empty
    `turn_ids` stops whatever turn is running, the same as the socket Stop, and
    is accepted only for a conversation durable turns do not track; `signal`
    then says whether the stop reached the running turn (`delivered`,
    `forwarded`) or nothing was running (`no_runner`, `not_running`,
    `not_running_here`)."""
    _hide_restricted_principal(user)
    refuse_driving_another_session(request, user, chat_id)
    repo = _get_repo(request)
    s = repo.get_session(chat_id)
    if s is None or (s.user_email != user["email"] and not _is_live_participant(repo, s, user)):
        raise HTTPException(404)
    if session_audience.hidden_under_view_as(s, user):
        raise HTTPException(404)
    durable = durable_turns_enabled()
    if not durable and body.turn_ids:
        snapshot = await asyncio.to_thread(turn_snapshot, chat_id, body.turn_ids)
        durable = snapshot is not None and snapshot.tracked
    if not body.turn_ids:
        if durable and await asyncio.to_thread(_conversation_tracked, chat_id):
            raise HTTPException(422, "turn_ids needs at least one turn id for a conversation with durable turns")
        signal = await asyncio.to_thread(_signal_running_turn, chat_id)
        log_safe(
            user_id=user["id"],
            action="chat.turn.cancel",
            resource=f"session:{chat_id}",
            params={"turn_ids": [], "states": [], "signal": signal},
        )
        if signal in (agent_run_cancel.SIGNAL_DELIVERED, agent_run_cancel.SIGNAL_FORWARDED):
            response.status_code = 202
        return TurnCancelResponse(
            turns=[], durable=False, poll_url=f"/api/chat/sessions/{chat_id}/status", signal=signal
        )
    if durable:
        decisions = await asyncio.to_thread(agent_run_cancel.request_turn_cancel, chat_id, body.turn_ids, user["id"])
        for decision in decisions:
            if decision["state"] == "stopped":
                try:
                    await _get_manager(request).publish_admitted_turn_state(chat_id, decision["turn_id"])
                except Exception:
                    logger.exception("chat %s: stopped turn notification failed", chat_id)
    else:
        decisions = await asyncio.to_thread(_signal_only_cancel, chat_id, body.turn_ids)
    log_safe(
        user_id=user["id"],
        action="chat.turn.cancel",
        resource=f"session:{chat_id}",
        params={"turn_ids": [d["turn_id"] for d in decisions], "states": [d["state"] for d in decisions]},
    )
    if any(d["state"] == "requested" for d in decisions):
        response.status_code = 202
    return TurnCancelResponse(
        turns=[TurnCancelItem(**d) for d in decisions],
        durable=durable,
        poll_url=f"/api/chat/sessions/{chat_id}/status",
    )


@router.post("/status/ticket", status_code=201, response_model=StatusStreamTicket)
async def issue_status_ticket(
    user: dict = Depends(require_chat_access),
):
    """Mint a WS ticket for the caller's PER-USER session status stream.

    Separate from the per-session ticket above because the socket it opens
    is a different thing: the chat stream carries ONE conversation's frames
    and dies when the user switches rows, while this one carries a state
    change for ANY of the caller's conversations and stays open for the
    life of the page. Same one-shot, TTL'd, coordination-backed ticket
    mechanism, under its own key prefix so a ticket for one can never open
    the other.
    """
    _reject_restricted_principal(user, "open the status stream")
    ticket = _issue_status_ticket(user["email"])
    log_safe(user_id=user["id"], action="chat.status.ticket", resource=f"user:{user['email']}")
    return {
        "ws_ticket": ticket,
        "ws_url": f"/api/chat/status/stream?ticket={ticket}",
    }


@router.websocket("/status/stream")
async def ws_status_stream(ws: WebSocket, ticket: str) -> None:
    """Forward every ``session_status`` frame published for one user.

    Built exactly like ``ws_stream`` above (consume a one-shot ticket, then
    accept) and like ``app/api/notifications_ws.py`` on the delivery side:
    the coordination handler may run on the Redis listener THREAD rather
    than this socket's event loop, so delivery is bounced onto the loop
    captured here. Messages are forwarded verbatim — the publisher already
    wrote the envelope, and re-encoding it here is one more place for the
    two sides to drift.
    """
    try:
        user_email = _consume_status_ticket(ticket)
    except CoordinationUnavailable:
        await ws.close(code=4503, reason="coordination_unavailable")
        return
    if user_email is None:
        await ws.close(code=4401, reason="invalid_or_expired_ticket")
        return

    await ws.accept()
    loop = asyncio.get_running_loop()

    async def _deliver(raw: str) -> None:
        try:
            await ws.send_text(raw)
        except Exception:
            logger.warning("session status delivery failed")

    def _handler(raw: str) -> None:
        asyncio.run_coroutine_threadsafe(_deliver(raw), loop)

    # Subscribe BEFORE announcing readiness: the client's reaction to
    # ``ready`` is to fetch `GET /api/chat/sessions` for the snapshot, and a
    # change published in the gap between the two would otherwise be lost
    # with nothing to heal it. ``ready`` still arrives first in practice —
    # nothing can be delivered until this coroutine yields, which the send
    # below is.
    unsubscribe = None
    try:
        unsubscribe = coordination().subscribe(status_channel(user_email), _handler)
    except CoordinationUnavailable:
        await ws.close(code=4503, reason="coordination_unavailable")
        return

    try:
        await ws.send_json({"type": "ready"})
        while True:
            frame = await ws.receive_json()
            # The only thing a client says on this socket: a keepalive, so a
            # proxy between it and here never reaps an idle connection on a
            # conversation that is quietly waiting for an approval.
            if isinstance(frame, dict) and frame.get("type") == "ping":
                await ws.send_json({"type": "pong"})
    except WebSocketDisconnect:
        pass
    except Exception:
        logger.exception("error in chat status WS handler")
    finally:
        unsubscribe()


def _require_own_session(request: Request, chat_id: str, user_email: str) -> None:
    s = _get_repo(request).get_session(chat_id)
    if s is None or s.user_email != user_email:
        raise HTTPException(404)


@router.post(
    "/sessions/{chat_id}/prepare",
    status_code=202,
    response_model=PrepareStarted,
    responses={409: {"model": SessionRuntimeUnavailableError}},
)
async def prepare_session(
    chat_id: str,
    request: Request,
    user: dict = Depends(require_chat_access),
):
    """Pre-warm this session's sandbox, on the bet that a message is coming.

    The browser calls this when the composer takes focus. On the kai-agent
    provider the engine's pre-model envelope — the container, the workspace
    materialization, the agent process and the MCP connects it blocks on — is
    most of the wait before a first answer, and none of it depends on what the
    user is about to type. Doing it while they type is the whole feature.

    A pre-warm that cannot happen is still 202: a provider that cannot
    pre-warm, an engine build without the route and a pre-warm that simply
    errors all answer ``{"started": false}`` and leave the next message to pay
    what it would have paid anyway. The refusals are 404 for an unknown
    session or someone else's, and 409 when the conversation's runtime can no
    longer start at all — the composer then offers a new conversation. A
    plugin check that runs in the background preparation instead surfaces
    as ``session_plugins_changed`` on attach or on the next message.
    """
    # Before anything subscripts `user`: a restricted principal arrives as a
    # frozen dataclass, so the ownership check below would raise TypeError and
    # answer 500 where 403 is the answer. Same guard, same reason, as
    # `create_session` — and an agent-API caller has no composer to focus.
    _reject_restricted_principal(user, "pre-warm a conversation")
    await asyncio.to_thread(_require_own_session, request, chat_id, user["email"])
    mgr = getattr(request.app.state, "chat_manager", None)
    if mgr is None:
        # An api-role replica hosts no sessions, so it has nothing to warm.
        return {"started": False}
    try:
        started = await mgr.prepare_session(chat_id, user["email"])
    except SessionRuntimeUnavailable as exc:
        raise HTTPException(status_code=409, detail={"error": exc.code, "message": str(exc)}) from exc
    if started:
        # Only the branch that actually spends something is audited: the
        # deduped calls are the common case (one per focus) and would bury the
        # log in rows describing work nobody did.
        log_safe(user_id=user["id"], action="chat.session.prepare", resource=f"session:{chat_id}")
    return {"started": started}


def _message_sources(
    m,
    user: dict,
    prior_tool_calls: list[Any] | None = None,
    prior_tool_results: list[Any] | None = None,
    artifact_cache: ArtifactResolver | None = None,
    user_text: str | None = None,
    prior_uses: list[Any] | None = None,
    subject_ref: str | None = None,
    record_resolver: RecordClaimResolver | None = None,
) -> dict:
    """The verdict for one assistant message, with a `document:` claim's
    ``url`` resolved for THIS reader (see app/chat/document_links.py) — the
    route admits only the owner or a live co-drive participant (a stranger
    404s above), so resolution is always scoped to the CALLER's own access,
    never the row owner's — a participant sees exactly the sources their own
    grants would show them, same as the owner would for themselves.

    ``prior_tool_calls``/``prior_tool_results`` are every EARLIER assistant
    message's own tool activity in this same session (see
    ``_message_rows``) — a follow-up that cites a document read two turns
    ago, without re-running the tool that named it, must see that turn's
    activity too or it reads as unverified for having answered from context
    it already held (TEAG-216)."""
    sources = sources_verdict(
        m.content or "",
        (prior_tool_calls or []) + (m.tool_calls or []),
        (prior_tool_results or []) + (parts_to_tool_results(m.parts) or []),
        chat_id=getattr(m, "session_id", None),
        checked=not (getattr(m, "client_msg_id", None) or "").startswith(AGENT_POST_KEY_PREFIX),
    ).to_dict()
    attach_card(sources, m.content or "", getattr(m, "created_at", None))
    attach_cant_help(sources, m.content or "")
    if any(c.get("kind") == "document" for c in sources.get("claims", [])):
        attach_document_urls(sources, user, read_scope_for_request(user))
    attach_record_sources(
        sources,
        user,
        getattr(m, "session_id", None),
        as_of=getattr(m, "created_at", None),
        resolver=record_resolver,
    )
    # The artifacts this answer was built from (#2983) — from the row's own
    # tool record, resolved for THIS reader under the agent read rule; a
    # no-op (no lookup) for a turn that read no artifact. `artifact_cache`
    # is the request's one resolver, so a conversation that reads the same
    # artifact on every turn resolves it once. Fail-soft: a failure costs
    # this row its artifact chips (and drops the model's own `artifact:`
    # claims, never delivered raw), not the transcript.
    with derivation_guard(getattr(m, "session_id", None), "history row", sources=sources):
        attach_artifact_sources(
            sources,
            getattr(m, "parts", None),
            user,
            cache=artifact_cache,
            user_text=user_text,
            prior_uses=prior_uses,
            content=m.content,
            subject_ref=subject_ref,
        )
    return sources


#: Page size for `GET /sessions/{id}/messages` when a caller opts into
#: paging (limit or cursor given). A transcript page is a different unit
#: than a sessions-listing page (a turn can carry a lot of content), so this
#: is its own literal rather than reusing SESSIONS_DEFAULT_PAGE_SIZE.
MESSAGES_DEFAULT_PAGE_SIZE = 200
MESSAGES_MAX_PAGE_SIZE = 500


def _own_client_msg_id(m: Any, user: dict) -> str | None:
    """The submit id the web client sent this user row under (migration
    0133) — for the caller's OWN rows only. It is what lets a tab that lost
    its socket mid-submit tell ITS submit from another tab's identical
    prompt when it asks what landed (chat.js's
    ``_reconcilePendingSubmitsAfterReload``), and no other reader has a use
    for it. None on a row from a surface without one, on a row written
    before the migration, and on the frozen DuckDB backend."""
    if getattr(m, "role", None) != "user":
        return None
    sender = getattr(m, "sender_email", None)
    if sender and sender != user.get("email"):
        return None
    return getattr(m, "client_msg_id", None)


def _recorded_turn_outputs(chat_id: str) -> list[dict]:
    from src.repositories import chat_turn_outputs_repo

    try:
        rows = chat_turn_outputs_repo().list_for_session(chat_id)
    except RequiresPostgresBackend:
        return []
    except Exception:
        logger.exception("chat history: recorded turn outputs lookup failed for session %s", chat_id)
        return []
    return [
        {
            "filename": row["name"],
            "size_bytes": row["size_bytes"],
            "turn_id": row["turn_id"],
            "created_at": row["recorded_at"],
        }
        for row in rows
    ]


def _row_time(row: dict) -> datetime:
    stamp = row.get("created_at")
    if not isinstance(stamp, datetime):
        return datetime.min.replace(tzinfo=UTC)
    return stamp if stamp.tzinfo is not None else stamp.replace(tzinfo=UTC)


def _files_by_turn(chat_id: str) -> dict[str, list[dict]]:
    from app.api.chat_session_files import _OUTPUTS_PREFIX, _harvested_rows
    from app.chat.artifact_harvest import is_helper_script_name, sanitize_filename

    by_turn: dict[str, list[dict]] = {}
    harvested = _harvested_rows(chat_id)
    harvested_turns = {row.get("turn_id") for row in harvested}
    recorded = [row for row in _recorded_turn_outputs(chat_id) if row["turn_id"] not in harvested_turns]
    rows = sorted(harvested + recorded, key=_row_time)
    newest_turn_by_name = {
        sanitize_filename(str(row.get("filename") or "")): row.get("turn_id") for row in rows if row.get("turn_id")
    }
    for row in rows:
        turn_id = row.get("turn_id")
        if not turn_id:
            continue
        name = sanitize_filename(str(row.get("filename") or ""))
        if newest_turn_by_name.get(name) != turn_id:
            continue
        by_turn.setdefault(turn_id, []).append(
            {
                "path": f"{_OUTPUTS_PREFIX}{name}",
                "name": name,
                "size_bytes": int(row.get("size_bytes") or 0),
            }
        )
    for turn_id, items in by_turn.items():
        deliverables = [item for item in items if not is_helper_script_name(item["name"])]
        if deliverables:
            by_turn[turn_id] = deliverables
    return by_turn


def _message_history_parts(message: Any) -> list[dict[str, Any]] | None:
    from src.repositories.agent_conversations_pg import AGENT_POST_KEY_PREFIX

    parts = _steering_history_parts(message)
    if not isinstance(parts, list):
        return parts
    marker_fields = ("scheduled_run_result", "background_run_result")
    result = []
    for part in parts:
        if not isinstance(part, dict) or not any(field in part for field in marker_fields):
            result.append(part)
            continue
        clean = {key: value for key, value in part.items() if key not in marker_fields}
        for field in marker_fields:
            marker = part.get(field)
            run_id = marker.get("run_id") if isinstance(marker, dict) else None
            client_key = getattr(message, "client_msg_id", None)
            if (
                getattr(message, "role", None) == "assistant"
                and part.get("type") == "text"
                and isinstance(marker, dict)
                and type(marker.get("v")) is int
                and marker["v"] == 1
                and isinstance(run_id, str)
                and re.fullmatch(r"run_[A-Za-z0-9_-]+", run_id)
                and isinstance(client_key, str)
                and client_key.startswith(prefix := f"{AGENT_POST_KEY_PREFIX}run:{run_id}:")
                and len(client_key) > len(prefix)
                and (field != "background_run_result" or client_key == f"{prefix}background-result-v1")
            ):
                clean[field] = {"v": 1, "run_id": run_id}
        result.append(clean)
    return result


def _message_row(
    m: Any,
    user: dict,
    prior_tool_calls: list[Any] | None = None,
    prior_tool_results: list[Any] | None = None,
    artifact_cache: ArtifactResolver | None = None,
    files_by_turn: dict[str, list[dict]] | None = None,
    user_text: str | None = None,
    prior_uses: list[Any] | None = None,
    subject_ref: str | None = None,
    record_resolver: RecordClaimResolver | None = None,
) -> dict:
    return {
        "id": m.id,
        "role": m.role,
        "content": m.content,
        "tool_calls": m.tool_calls,
        # The turn's ordered shape, so a reload renders prose and tool
        # cards in the sequence they actually happened (#1504). NULL for a
        # row written before schema v123 — the client falls back to the
        # positionless `tool_calls` above and renders those after the
        # answer, which is all the old row can honestly support.
        "parts": _message_history_parts(m),
        # The composer reads this for two filters, both of which are dead
        # without it: the ArrowUp prompt-recall stack (a co-drive peer's
        # prompt must not surface under the owner's history) and
        # `renderMessage`'s peer-attribution badge, which otherwise
        # disappears on every reload. `/api/chat/copresence` already
        # exposed the field to participants, and this route now admits
        # them too (a stranger still 404s above), so it discloses
        # nothing new.
        "sender_email": m.sender_email,
        # Raw datetime, not .isoformat() — the app's datetime encoder
        # (app/serialization.py) labels the naive-UTC value `+00:00`;
        # pre-stringified it went out offset-less and the browser
        # parsed it as local time, shifting every reloaded bubble's
        # timestamp by the viewer's UTC offset.
        "created_at": m.created_at,
        # NULL on a row written before migration 0117, and always NULL on
        # the frozen DuckDB backend (PG-only column, dropped on write —
        # the `chat_messages` cache-token precedent). What the web client
        # stamps onto the reloaded article so the feedback thumbs
        # (POST .../feedback) know which turn a reload's answer belongs
        # to, same as the live frame already carries (§3.2).
        "turn_id": getattr(m, "turn_id", None),
        "client_msg_id": _own_client_msg_id(m, user),
        # Recomputed on read rather than stored (see app/chat/sources.py):
        # the pair it needs is already here, so this costs no column, no
        # migration step and no DuckDB/Postgres parity surface — and a
        # better matcher improves history instead of only new answers.
        **(
            {
                "sources": _message_sources(
                    m,
                    user,
                    prior_tool_calls,
                    prior_tool_results,
                    artifact_cache,
                    user_text,
                    prior_uses,
                    subject_ref,
                    record_resolver,
                )
            }
            if m.role == "assistant"
            else {}
        ),
        **({"files": files_by_turn.get(m.turn_id, [])} if m.role == "assistant" and files_by_turn is not None else {}),
    }


def _standing_instruction_events(rows: list[Any]) -> dict[str, list[dict]]:
    if not rows:
        return {}
    try:
        from src.standing_instructions import capture, settings

        if not settings.enabled():
            return {}
        return capture.events_by_message(str(rows[0].session_id))
    except Exception:
        logger.warning("standing instruction events could not be read", exc_info=True)
        return {}


def _agent_question_cards(rows: list[Any], user: dict) -> dict[str, dict]:
    from src.agent_tasks.questions import CARD_KEY
    from src.repositories import agent_questions_repo, use_pg
    from src.repositories.agent_conversations_pg import AGENT_POST_KEY_PREFIX

    if not use_pg():
        return {}
    prefix = f"{AGENT_POST_KEY_PREFIX}{CARD_KEY}:"
    ids = [
        m.id
        for m in rows
        if getattr(m, "role", None) == "assistant" and str(getattr(m, "client_msg_id", None) or "").startswith(prefix)
    ]
    if not ids:
        return {}
    try:
        found = agent_questions_repo().for_messages(ids, addressee_user_id=str(user["id"]))
    except Exception:
        logger.warning("agent question cards could not be read", exc_info=True)
        return {}
    return {
        message_id: {
            "question_id": q["id"],
            "state": q["state"],
            "paused": bool(q["paused"]),
            "expires_at": q["expires_at"],
            "answered": q["answered_at"] is not None,
            "answered_late": q["late_answer_at"] is not None,
            "for_owner": bool(q.get("for_owner")),
            "why": q.get("why"),
            "exchange": _exchange_card(q["id"], user) if q.get("for_owner") else None,
        }
        for message_id, q in found.items()
    }


def _handoff_cards(rows: list[Any], user: dict) -> dict[str, dict]:
    from src.repositories import use_pg

    if not use_pg():
        return {}
    keys = {
        str(m.id): str(getattr(m, "client_msg_id", None) or "")
        for m in rows
        if getattr(m, "role", None) == "assistant" and "handoff_" in str(getattr(m, "client_msg_id", None) or "")
    }
    if not keys:
        return {}
    try:
        from src.agent_handoffs.service import message_cards

        return message_cards(keys, str(user["id"]))
    except Exception:
        logger.warning("agent handoff cards could not be read", exc_info=True)
        return {}


def _exchange_card(question_id: str, user: dict) -> dict | None:
    try:
        from src.agent_exchanges.service import card_view

        return card_view(str(question_id), str(user["id"]))
    except Exception:
        logger.warning("agent exchange card for %s could not be read", question_id, exc_info=True)
        return None


def _message_rows(
    rows: list[Any],
    user: dict,
    seed_tool_calls: list[Any] | None = None,
    seed_tool_results: list[Any] | None = None,
    *,
    seed_artifact_uses: list[Any] | None = None,
    history_rows: list[Any] | None = None,
    subject_ref: str | None = None,
    stamp_artifacts: bool = True,
    stamp_any_row: bool = False,
    files_by_turn: dict[str, list[dict]] | None = None,
) -> list[dict]:
    """One row per message, oldest first, each assistant row's `sources`
    verdict checked against every EARLIER assistant message's tool activity
    in ``rows`` too — not just its own turn (TEAG-216): a follow-up that
    answers from context it already holds, without re-running the tool that
    named a document, must not be shown as citing something nobody ever
    read. ``rows`` must already be oldest-first (both call sites below
    fetch it that way).

    ``seed_tool_calls``/``seed_tool_results`` start the accumulator instead
    of an empty one — for the ``after_id`` branch below, whose ``rows`` is
    only the tail of the conversation and would otherwise re-open TEAG-216
    for exactly the messages it returns.

    ``history_rows`` (oldest first; ``rows`` itself when omitted) is the
    window the "Artifacts in this conversation" strip is aggregated over
    (#2983, ``conversation_artifacts``) — the newest
    :data:`ARTIFACTS_WINDOW` messages, the same slice the live path folds
    (see ``_artifact_history``): the aggregate is stamped as ``artifacts``
    on the LAST assistant row of ``rows``, which is where the live path
    puts it too (the `assistant_message` frame), so a reload and a live
    turn draw the same strip. ``subject_ref`` is the session's own artifact
    subject, listed as ``discussed``. ``stamp_artifacts=False`` skips the
    aggregate — the paged transcript branch, whose page is not the
    conversation and whose callers (the companion page, `agnes chat
    transcript`) draw no strip.

    Synchronous and repository-bound (a verdict pass plus artifact
    lookups per assistant row): the route runs it through
    ``asyncio.to_thread``. One :class:`ArtifactResolver` serves every row
    AND the aggregate, so each distinct artifact is resolved once per
    request."""
    prior_tool_calls: list[Any] = list(seed_tool_calls or [])
    prior_tool_results: list[Any] = list(seed_tool_results or [])
    artifact_cache = ArtifactResolver(user)
    record_resolver = RecordClaimResolver(user, getattr(rows[0], "session_id", None) if rows else None)
    out: list[dict] = []
    prior_uses: list[Any] = list(seed_artifact_uses or [])
    user_text: str | None = None
    instruction_events = _standing_instruction_events(rows)
    question_cards = _agent_question_cards(rows, user)
    handoff_cards = _handoff_cards(rows, user)
    for m in rows:
        out.append(
            _message_row(
                m,
                user,
                prior_tool_calls,
                prior_tool_results,
                artifact_cache,
                files_by_turn,
                user_text,
                prior_uses,
                subject_ref,
                record_resolver,
            )
        )
        if m.role == "user" and m.id in instruction_events:
            out[-1]["standing_instruction_events"] = instruction_events[m.id]
        if m.id in question_cards:
            out[-1]["agent_question"] = question_cards[m.id]
        if str(m.id) in handoff_cards:
            out[-1]["agent_handoff"] = handoff_cards[str(m.id)]
        extend_tool_history(m, prior_tool_calls, prior_tool_results)
        if m.role == "user":
            user_text = m.content
        elif m.role == "assistant":
            prior_uses.extend(read_uses(artifact_uses(getattr(m, "parts", None))))
    last_assistant = next((row for row in reversed(out) if row.get("role") == "assistant"), None)
    if last_assistant is None and stamp_any_row and out:
        last_assistant = out[-1]
    if stamp_artifacts and last_assistant is not None:
        history = rows if history_rows is None else history_rows
        # Always stamped, an empty list included — the client clears the
        # strip on `[]`; a failure stamps `[]` too (fail-soft, one warning).
        last_assistant["artifacts"] = []
        with derivation_guard(getattr(rows[0], "session_id", None) if rows else None, "conversation strip"):
            last_assistant["artifacts"] = conversation_artifacts(
                [getattr(m, "parts", None) for m in history if getattr(m, "role", None) == "assistant"],
                user,
                subject_ref=subject_ref,
                cache=artifact_cache,
            )
    return out


#: ``ARTIFACTS_WINDOW`` — the window the artifact strip is aggregated over —
#: is defined next to the derivation (``app/chat/artifact_sources.py``) and
#: imported above, so the reload here and the live path
#: (``app/chat/manager.py``, ``strip_prior_parts``) are pinned to ONE number:
#: the reload folds the newest ``ARTIFACTS_WINDOW`` rows including the turn
#: just answered, the live path the newest ``ARTIFACTS_WINDOW - 1`` prior
#: rows plus the frame (review on #3017).


def _artifact_history(repo: Any, chat_id: str, rows: list[Any]) -> list[Any]:
    """The rows the strip aggregates over, oldest first: ``rows`` itself
    while the conversation fits inside :data:`ARTIFACTS_WINDOW` (it IS the
    whole conversation, no second read), else the NEWEST window — the
    slice the live path uses — rather than the oldest slice the bounded
    transcript reload happens to show (review on PR E)."""
    if len(rows) < ARTIFACTS_WINDOW:
        return rows
    return list(reversed(repo.list_recent_messages(chat_id, limit=ARTIFACTS_WINDOW)))


def _artifact_subject_ref(session: Any) -> str | None:
    """The artifact an ``artifact-discuss`` / ``artifact-companion`` session
    is about (its ``profile_subject_id``), or ``None`` for any other
    session — the same two profiles ``profile_subject_summary`` draws the
    "Discussing" line for."""
    from app.chat.profiles import ARTIFACT_DISCUSS_SLUG

    if getattr(session, "profile", None) in (ARTIFACT_DISCUSS_SLUG, ARTIFACT_COMPANION_SLUG):
        return getattr(session, "profile_subject_id", None) or None
    return None


_BACKWARD_SEED_MESSAGES = 200


def _backward_page(s: Any, user: dict, *, cursor: str | None, limit: int | None) -> dict:
    from app.cursor import decode_id_cursor, encode_id_cursor, raise_invalid_cursor
    from src.repositories import agent_conversation_repo

    try:
        before_id = decode_id_cursor(cursor, scope=s.id) if cursor else None
        rows, more = agent_conversation_repo().list_messages_before(
            s.id,
            before_id=before_id,
            limit=limit or MESSAGES_DEFAULT_PAGE_SIZE,
        )
    except (ValueError, LookupError):
        raise_invalid_cursor()
    seed_tool_calls: list[Any] = []
    seed_tool_results: list[Any] = []
    seed_artifact_uses: list[Any] = []
    if rows and more:
        from app.chat.artifact_sources import artifact_uses, read_uses
        from app.chat.message_parts import extend_tool_history

        preceding, _ = agent_conversation_repo().list_messages_before(
            s.id,
            before_id=rows[0].id,
            limit=_BACKWARD_SEED_MESSAGES,
        )
        for m in preceding:
            extend_tool_history(m, seed_tool_calls, seed_tool_results)
            if getattr(m, "role", None) == "assistant":
                seed_artifact_uses.extend(read_uses(artifact_uses(getattr(m, "parts", None))))
    newest = before_id is None
    history_rows = None
    if newest and rows and (more or len(rows) >= ARTIFACTS_WINDOW):
        from src.repositories import chat_message_repo

        history_rows = list(reversed(chat_message_repo().list_recent_messages(s.id, limit=ARTIFACTS_WINDOW)))
    page = _message_rows(
        rows,
        user,
        seed_tool_calls,
        seed_tool_results,
        seed_artifact_uses=seed_artifact_uses,
        history_rows=history_rows,
        subject_ref=_artifact_subject_ref(s),
        stamp_artifacts=newest,
        stamp_any_row=newest,
        files_by_turn=_files_by_turn(s.id) if s.user_email == user["email"] else {},
    )
    body: dict[str, Any] = {
        "messages": page,
        "next_cursor": encode_id_cursor(rows[0].id, scope=s.id) if more and rows else None,
    }
    if before_id is None:
        body["agent_post_seq"] = int(getattr(s, "thread_agent_post_seq", 0) or 0)
    return body


@router.get(
    "/sessions/{chat_id}/messages",
    response_model=list[ChatMessage] | MessagesPage,
    response_model_exclude_unset=True,
)
def list_messages(
    chat_id: str,
    request: Request,
    after_id: str | None = None,
    # No `le=` — same reasoning as `list_sessions` above (task-13
    # final-review I-3): the ceiling is checked below via the shared
    # `app.cursor.check_limit` so this route answers the same typed
    # `400 invalid_query` rather than FastAPI's unparseable bare `422`.
    limit: int | None = Query(None, ge=1),
    cursor: str | None = Query(None),
    direction: Literal["forward", "backward"] = Query("forward"),
    user: dict = Depends(require_chat_access),
):
    """This session's messages, oldest first — the route the web client's
    ``loadAndRenderHistory()`` calls on every ``/chat?session=<id>`` open,
    including the owner's own reload.

    Also admits a live co-drive participant, not just the owner (mirrors
    ``reissue_ticket`` right above and ``GET /api/chat/{id}/messages`` in
    ``app/api/chat_copresence.py``, which already did): a collaborator
    invited into a co-session reaches this exact ``chat_id`` from the
    "Shared with me" rows on ``/chats`` (``_chats_rows`` in
    ``app/web/router.py``), and that link 404ing here — even though the
    co-drive backend already supports them — is the reported symptom
    ("your chat links still aren't working for me").

    Shape contract, same rule as `GET /sessions` (spec §5.3/§8): a call with
    neither `limit` nor `cursor` returns the historical bare array every
    existing caller (the chat page's reload, `test_chat_api.py`) reads;
    passing either opts into the paged envelope `{"messages": [...],
    "next_cursor": ...}` — what `agnes chat transcript` uses to walk the
    whole thread without a cap, never the caller of a single in-memory page.
    That paging is KEYSET (`app.cursor.encode_id_cursor`, the last message
    of the page) rather than an offset, so "without a cap" costs one
    repository read per page instead of re-reading the thread each time;
    `ChatRepository.list_messages`' own 500-row default never bounds it,
    because each page asks for exactly `limit + 1`.

    ``direction=backward`` selects from the newest end instead, in the same
    envelope: the page holds the newest ``limit`` messages (oldest first
    within the page) and ``next_cursor`` names the page just older, or is
    null at the start of the conversation. It needs a Postgres app-state
    backend. A main conversation read without ``limit``/``cursor``/
    ``direction`` returns the historical bare array like any other.
    """
    check_limit(limit, MESSAGES_MAX_PAGE_SIZE)
    repo = _get_repo(request)
    s = repo.get_session(chat_id)
    if s is None or (s.user_email != user["email"] and not _is_live_participant(repo, s, user)):
        raise HTTPException(404)
    if session_audience.hidden_under_view_as(s, user):
        raise HTTPException(404)
    if is_agent_thread(s) and not main_conversation_runnable(s):
        raise HTTPException(404)
    if direction == "backward":
        return _backward_page(s, user, cursor=cursor, limit=limit)
    paged = limit is not None or cursor is not None
    if not paged:
        # The historical bare array keeps the repository's own default
        # slice — it is the web reload's payload, deliberately bounded.
        files_by_turn = _files_by_turn(chat_id) if s.user_email == user["email"] else {}
        seed_tool_calls: list[Any] = []
        seed_tool_results: list[Any] = []
        if after_id:
            # A delta fetch ("what's new since X") — chat.js's
            # `_ownRowsAfter`, reconciling a tab's own just-sent submits
            # after a reconnect — must not start its verification
            # accumulator empty, or it re-opens TEAG-216 for exactly the
            # messages it returns. Seeded from everything at or before the
            # cursor (see `tool_history_at_or_before`); `_message_rows`
            # below folds each returned row's own activity into the next
            # one's context, in order, same as the plain and live paths.
            recent = repo.list_recent_messages(chat_id)
            seed_tool_calls, seed_tool_results = tool_history_at_or_before(after_id, recent)
            seed_artifact_uses = artifact_read_uses_at_or_before(after_id, recent)
            # The artifact strip is aggregated over the newest
            # ARTIFACTS_WINDOW messages (the live path's window), not the
            # delta — `recent` is newest-first, the aggregate wants
            # oldest-first. Off the event loop: see _message_rows.
            return _message_rows(
                repo.list_messages(chat_id, after_id=after_id),
                user,
                seed_tool_calls,
                seed_tool_results,
                seed_artifact_uses=seed_artifact_uses,
                history_rows=list(reversed(recent)),
                subject_ref=_artifact_subject_ref(s),
                files_by_turn=files_by_turn,
            )
        rows = repo.list_messages(chat_id)
        return _message_rows(
            rows,
            user,
            history_rows=_artifact_history(repo, chat_id, rows),
            subject_ref=_artifact_subject_ref(s),
            files_by_turn=files_by_turn,
        )
    try:
        # KEYSET, not offset (Devin Review on #2529, round 3): the cursor
        # names the LAST message of the previous page, so each request reads
        # exactly one page from the repository. The earlier offset cursor
        # made the server re-read the whole thread per page — quadratic for
        # the long-transcript export this paging exists to serve. `cursor`
        # wins over `after_id` when both arrive: it already accounts for
        # where the first page started.
        # `scope=chat_id` binds the cursor to THIS conversation: one
        # conversation's cursor replayed against another used to resolve
        # that conversation's message and silently skip everything older
        # (Devin Review on #2529, round 5). The repository now scopes the
        # `after_id` lookup by session too, so a hand-written `after_id`
        # cannot reach across conversations either.
        resume_id = decode_id_cursor(cursor, scope=chat_id) if cursor else after_id
    except ValueError:
        raise_invalid_cursor()
    if cursor and resume_id and not repo.has_message(chat_id, resume_id):
        # A well-formed cursor for this conversation that names a message it
        # no longer has (deleted mid-export) is not a position in it — say so
        # instead of quietly restarting the transcript from the top.
        raise_invalid_cursor()
    size = limit or MESSAGES_DEFAULT_PAGE_SIZE
    # One row beyond the page is what says whether there IS a next page,
    # without counting (or fetching) the rest of the thread.
    rows = repo.list_messages(chat_id, after_id=resume_id, limit=size + 1)
    more = len(rows) > size
    rows = rows[:size]
    # Project only the page (task-5-review Important 4): `_message_row` runs
    # `_message_sources` — a sources-verdict pass plus a
    # `resolve_document_url` lookup per `document:` claim — for every
    # assistant message. `_message_rows` accumulates prior tool activity only
    # WITHIN this page — a document read on an earlier, not-yet-fetched page
    # can still show unverified here; the unpaged branch above (the web
    # reload's own payload) sees the whole bounded history in one call and
    # does not have this gap.
    page = _message_rows(rows, user, stamp_artifacts=False)
    body: dict[str, Any] = {
        "messages": page,
        "next_cursor": encode_id_cursor(rows[-1].id, scope=chat_id) if more and rows else None,
    }
    if not more:
        body["agent_post_seq"] = int(getattr(s, "thread_agent_post_seq", 0) or 0)
    return body


@router.delete("/sessions/{chat_id}", status_code=204)
async def archive_session(
    chat_id: str,
    request: Request,
    user: dict = Depends(require_chat_access),
):
    repo = _get_repo(request)
    s = repo.get_session(chat_id)
    if s is None or s.user_email != user["email"]:
        raise HTTPException(404)
    refuse_agent_thread(s)
    # The same rule as `PUT /archived` above — this route archives too, so it
    # must not hide a live sandbox either. Through `_kill_quietly` rather
    # than `_get_manager` so the role-split shapes work here as well: a
    # replica with no manager forwards to the owning gateway instead of
    # answering 503 for a conversation it simply does not host.
    torn_down, why = await _kill_quietly(request, chat_id, reason="user_archive", confirm=True)
    if not torn_down:
        raise _teardown_failed(why, operation="archived")
    repo.archive_session(chat_id)
    # F4 (audit-full-coverage plan, Task 8): direct safety net alongside the
    # kill()-path finalize hook above — best-effort, never blocks archive.
    try:
        from app.chat.session_export import export_chat_session_jsonl

        export_chat_session_jsonl(chat_id)
    except Exception:
        logger.exception("chat session export failed on archive for %s", chat_id)
    log_safe(
        user_id=user["id"],
        action="chat.session.archive",
        resource=f"session:{chat_id}",
        params={"archived": True},
    )


async def _flush_gap_replay(ws: WebSocket, gate: GapReplayGate, mgr: ChatManager, chat_id: str, last_seq: int) -> None:
    """Send the gap-replay (or ``full_refresh``) for a just-reconnected WS,
    then release ``gate`` so buffered + future live frames reach the socket.

    CRITICAL fix (2026-07-18 — reconnect replay silent-gap race): this is
    called AFTER the caller has already seated ``gate`` as a live sink via
    ``mgr.attach``/``mgr.add_sink`` — never before. The previous design
    computed this replay BEFORE seating the sink; a frame broadcast in that
    window landed in neither the snapshot nor live delivery and was
    silently lost (the client only dedups by seq — it cannot detect a gap
    it was never told about). Seating first closes that window: from the
    moment ``attach()``/``add_sink()`` returns, every broadcast for this
    session is captured — either directly in ``gate``'s buffer (if it
    raced with this function) or in the replay stream this function reads
    from (or, in the overlap case, both — ``gate.release`` de-duplicates).

    ``last_seq`` comes straight off the connect query string — a client
    that has never seen a frame for this chat (first-ever open; history
    for that case comes from ``GET /sessions/{id}/messages`` instead)
    sends ``0`` or omits it, which ``replay_since`` treats as "nothing to
    replay", not a gap (wave-2F task 3 — see ``app.chat.replay``).

    Frames at or past ``mgr.turn_buffer_min_seq(chat_id)`` are excluded
    from the stream-replay side: ``attach()``'s own ``_seat_sink`` (or
    ``add_sink``) already unconditionally queued the WHOLE in-flight turn
    buffer into ``gate`` before this function ever runs — replaying those
    same frames again from the stream would double-count them ahead of
    ``gate.release``'s de-dup (which only catches an EXACT seq match, and
    the turn-buffer frames are real, seq'd entries that would exact-match).
    """
    outcome = await replay_since(chat_id, last_seq)
    if outcome.full_refresh:
        await ws.send_json(stamp_frame(chat_id, {"type": "full_refresh"}))
        await gate.release()
        return
    turn_min = mgr.turn_buffer_min_seq(chat_id)
    frames = outcome.frames if turn_min is None else [f for f in outcome.frames if f.get("seq", 0) < turn_min]
    await gate.release(extra_frames=frames)


async def _send_answer_frame(ws: WebSocket, chat_id: str, frame: dict[str, Any]) -> None:
    """Put one socket's answer to its own submit on the wire — the ack, the
    nack, a ``delivery_failed``, a ``runner_not_ready`` — UNSEQUENCED.

    These frames are private to the socket that sent the submit: not turn
    frames, in no replay buffer, never re-delivered — so a ``seq`` buys them
    nothing and costs the turn. Stamped, they took a number from the
    session's counter WITHOUT ``_broadcast``'s per-session ordering lock, so
    an ack stamped 11 could reach the socket before the turn frame stamped
    10, and the client's dedup guard (which drops anything at or below the
    highest seq it has applied) then discarded the turn frame — a ``done``
    lost that way left the turn indicator spinning (review on #2701,
    round 9). The client applies a frame without a numeric ``seq`` as-is and
    its watermark does not move. Unstamped, the answer also needs no
    coordination backend: the very outage behind an ``InboundPublishFailed``
    used to make the stamp raise and swallow the answer (round 5).
    """
    await ws.send_json(frame)


#: WebSocket close code for an `artifact-companion` refused at the lifecycle
#: boundary (attach/spawn/resume). In chat.js's `WS_CLOSE_REJECTED`, so the
#: client neither retries nor reports a dropped connection.
WS_CLOSE_COMPANION_REFUSED = 4409

WS_CLOSE_SANDBOX_START_FAILED = 4513


async def _close_session_runtime_unavailable(ws: WebSocket, chat_id: str, exc: SessionRuntimeUnavailable) -> None:
    try:
        frame = {"type": "error", "kind": exc.code, "message": str(exc), "persisted": exc.persisted}
        if exc.client_msg_id:
            frame["client_msg_id"] = exc.client_msg_id
        if exc.persisted_message_id:
            frame["message_id"] = exc.persisted_message_id
        await _send_answer_frame(ws, chat_id, frame)
    finally:
        await ws.close(code=4409, reason=exc.code)


async def _send_companion_refusal(ws: WebSocket, chat_id: str, refused: CompanionRefused) -> None:
    """The `companion_access` error frame — the same one the manager's
    per-turn gate broadcasts — for a refusal raised outside that gate."""
    from app.chat.manager import companion_refusal_frame

    await _send_answer_frame(ws, chat_id, companion_refusal_frame(refused.reason))


async def _notify_question_answer_refusal(ws: WebSocket, chat_id: str, request_id: str, delivery: Delivery) -> None:
    """Devin review follow-up on #2862 ("Question refusal permanently
    disables answer controls"): the question card disables its Submit/
    Dismiss the instant it sends the `question_answer` frame — before this,
    a `Delivery(FAILED, "concurrency_cap")` (the answer never reached the
    runner because the sender was at their cap) was silently dropped here,
    so those controls stayed disabled until the gate's own timeout or a
    reload. Named by `request_id` so only the ONE card that was refused
    reopens — every other question card on screen, and every other refusal
    reason (`unknown_request`: the runner already resolved it and a
    `question_resolved` broadcast is what closes that card;
    `companion_access_revoked`: access is gone, staying disabled is
    correct), is untouched."""
    if delivery.reason == "concurrency_cap":
        await _send_answer_frame(
            ws, chat_id, {"type": "question_answer_refused", "request_id": request_id, "reason": "concurrency_cap"}
        )


async def _close_companion_refused(ws: WebSocket, chat_id: str, refused: CompanionRefused) -> None:
    try:
        await _send_companion_refusal(ws, chat_id, refused)
    except Exception:
        logger.debug("companion refusal frame not delivered before close for %s", chat_id, exc_info=True)
    await ws.close(code=WS_CLOSE_COMPANION_REFUSED, reason="companion_access_revoked")


async def _answer_delivery_failed(
    ws: WebSocket,
    chat_id: str,
    *,
    persisted: bool = False,
    client_msg_id: str | None = None,
    message_id: str | None = None,
) -> None:
    """TEAG-126 ("submitted prompts silently disappear"): a ``user_msg``
    that raised something other than the cases ``reader_loop`` already
    handles narrowly (a booting sandbox, a sender-limit refusal, the
    server's own drain) — an ``InboundPublishFailed``, a DB error out of
    ``append_message``, a ``SandboxCapacityError`` at attach on the docker
    provider. That used to unwind the WS handler and let uvicorn close the
    socket, which the client could not tell apart from its message never
    having reached the tab at all. Answering on the SAME socket instead
    gives it an explicit "no" it can act on (chat.js's
    ``_pendingUndeliveredSubmit`` / ``_restoreUndeliveredSubmit`` puts the
    text back for a retry) instead of silence.

    The traceback goes to the server log; the client gets fixed copy
    only — never the exception text, per the security playbook's "no
    internals to the client" rule."""
    logger.exception("undelivered user_msg for chat %s (persisted=%s)", chat_id, persisted)
    frame: dict[str, Any] = {
        "type": "error",
        "kind": "delivery_failed",
        # ``persisted`` tells the client whether the row exists: only a
        # submit that never got that far goes back into the composer for a
        # retry (a retry of a persisted one would land a second row).
        "persisted": persisted,
        "message": DELIVERY_FAILED_AFTER_PERSIST_MESSAGE if persisted else _DELIVERY_FAILED_MESSAGE,
    }
    if client_msg_id:
        frame["client_msg_id"] = client_msg_id
    if message_id:
        frame["message_id"] = message_id
    await _send_answer_frame(ws, chat_id, frame)


#: The sentence the `error` frame carries for a refused `artifacts` field —
#: authored copy the chat renders verbatim. Names no artifact: whether a ref
#: the sender may not read exists is exactly what must not leak.
_ARTIFACT_ATTACH_MESSAGES: dict[str, str] = {
    "artifact_not_found": (
        "One of the attached artifacts could not be found, or you cannot read it. Your message was not sent — "
        "remove that attachment and send again."
    ),
    "artifacts_invalid": (
        "The attached artifacts could not be read as sent — at most five per message, each by its id or link. "
        "Your message was not sent."
    ),
}


class _RefusalBudget:
    """A per-socket cap on refused ``user_msg`` frames. Attachment refs are
    resolved BEFORE the sender limits run, so a refused frame used to be
    free: after ``limit`` consecutive refusals inside ``window_s`` the next
    frame is nacked ``rate_limit`` instead of being resolved at all; an
    accepted frame resets the count. Memory-only, one per socket."""

    def __init__(self, *, limit: int = 8, window_s: float = 60.0, clock: Any = None) -> None:
        self.limit = limit
        self.window_s = window_s
        self._clock = clock or time.monotonic
        self._refusals: list[float] = []

    def _prune(self) -> None:
        cutoff = self._clock() - self.window_s
        self._refusals = [t for t in self._refusals if t > cutoff]

    def note_refused(self) -> bool:
        """Record one refusal; True once the budget is spent."""
        self._prune()
        self._refusals.append(self._clock())
        return len(self._refusals) >= self.limit

    def note_accepted(self) -> None:
        self._refusals = []

    def exhausted(self) -> bool:
        self._prune()
        return len(self._refusals) >= self.limit


_REFUSAL_BUDGET_MESSAGE = "Too many refused messages in a row. Wait a minute before sending again."


async def _compose_user_msg(
    ws: WebSocket,
    repo: Any,
    chat_id: str,
    user_email: str,
    text: str,
    raw_selection: Any,
    *,
    client_msg_id: str | None,
    raw_artifacts: Any = None,
    budget: _RefusalBudget | None = None,
    images: Any = None,
) -> str | None:
    """The text ONE ``user_msg`` frame persists — ``text`` itself, or, for a
    frame carrying a ``selection`` on an artifact-bound session (a
    companion, or a bound ``artifact-discuss`` conversation whose selection
    names its docked ``target`` — checked as the sender, who must own the
    conversation), the server-grounded block ahead of it
    (``app.chat.artifact_selection``: caps re-applied, the quote verified
    against the BOUND/target version as the reader, rendered inside the
    untrusted-content fence; a ``pick`` or
    ``region`` kind — ``app.chat.artifact_selection_rich`` — also resolves
    its bound queries as the reader), or, for a frame
    carrying ``artifacts`` (the composer's "+ → Artifact" chips, on ANY
    web session), the attached-artifacts block ahead of that
    (``app.chat.artifact_attachments``: every ref resolved as the sender
    under the Discuss rule, identifiers in the instruction, titles fenced).
    ``None`` when the frame was refused instead, in which case the refusal
    is already on the socket: a ``user_message_nack`` naming
    ``selection_unsupported`` (not artifact-bound — the field is refused,
    never silently stripped), ``selection_invalid`` (shape or caps), or a
    docked target the sender may not use (``artifact_not_found``,
    ``artifact_chat_disabled``, ``selection_version_unavailable``,
    ``selection_sender_not_owner``), the
    companion's own ``companion_access`` error + nack when the reader may
    no longer read the artifact by the stored reference, or an ``error``
    frame naming the submit + nack for ``artifact_not_found`` (one ref the
    sender may not read — nothing about it is named) / ``artifacts_invalid``
    (shape or the cap of five) / ``requires_postgres_backend`` (the frozen
    DuckDB app-state backend has no artifacts), and ``rate_limit`` once the
    socket's ``budget`` of consecutive refusals is spent. Nothing is
    persisted on a refusal.

    Off the event loop: grounding reads the artifact row and the version's
    HTML from the object store; attaching reads the artifact rows. The
    audit rows record the verdict and lengths, or the artifact ids and a
    count — a quote or a title is content and never enters ``params``.
    """
    if raw_selection is None and raw_artifacts is None and content_refusal(text) is None:
        # An accepted frame all the same: it clears the socket's run of
        # refusals (Devin on #3021 — without this, eight refused attachments
        # locked the next valid one out for the whole window, however many
        # plain messages went through in between).
        if budget is not None:
            budget.note_accepted()
        return text
    from app.chat.artifact_attachments import AttachmentRefused
    from app.chat.artifact_selection import SelectionRefused
    from src.repositories import RequiresPostgresBackend

    async def _refuse(kind: str, message: str | None) -> None:
        """An ``error`` frame naming the submit (``persisted: false`` puts
        the text back in the sender's composer) when there is a sentence
        to show, then the nack that ends the submit's tracking."""
        if message is not None:
            err: dict[str, Any] = {"type": "error", "kind": kind, "persisted": False, "message": message}
            if client_msg_id:
                err["client_msg_id"] = client_msg_id
            await _send_answer_frame(ws, chat_id, err)
        nack: dict[str, Any] = {"type": "user_message_nack", "reason": kind}
        if client_msg_id:
            nack["client_msg_id"] = client_msg_id
        await _send_answer_frame(ws, chat_id, nack)

    if budget is not None and budget.exhausted():
        await _refuse("rate_limit", _REFUSAL_BUDGET_MESSAGE)
        return None
    if raw_selection is None and raw_artifacts is None:
        if budget is not None:
            budget.note_refused()
        return text

    def _compose() -> tuple[str, Any, list[Any]]:
        from app.chat.artifact_attachments import parse_refs, render_attached, resolve_attachments
        from app.chat.artifact_selection import prepare_selection
        from src.repositories import users_repo

        session = repo.get_session(chat_id)
        # The reader is the socket's ticket holder — the session's owner
        # for a selection (a companion is never co-driven), the sender for
        # an attachment. A row for them must exist for the read to be
        # theirs; without one the composers refuse below.
        user = users_repo().get_by_email(user_email) if session is not None else None
        pending = prepare_selection(session, user, raw_selection, text)
        attached = resolve_attachments(user, parse_refs(raw_artifacts)) if raw_artifacts is not None else []
        staging = images if pending.carries_images else None
        lookup = getattr(repo, "get_message_by_client_msg_id", None)
        if staging is not None and client_msg_id and lookup is not None and lookup(chat_id, client_msg_id):
            staging = None

        def _wrap(body: str) -> str:
            return render_attached(attached, body) if raw_artifacts is not None else body

        composed, grounded = pending.finish(staging=staging, wrap=_wrap)
        return composed, grounded, attached

    try:
        composed, grounded, attached = await asyncio.to_thread(_compose)
    except SelectionRefused as exc:
        if budget is not None:
            budget.note_refused()
        await _refuse(exc.reason, None)
        return None
    except AttachmentRefused as exc:
        # The sentence names no artifact: a ref the sender may not read must
        # not learn whether it exists.
        if budget is not None:
            budget.note_refused()
        await _refuse(exc.reason, _ARTIFACT_ATTACH_MESSAGES[exc.reason])
        return None
    except RequiresPostgresBackend as exc:
        # The frozen DuckDB app-state backend has no artifacts: the typed
        # refusal every PG-only surface answers, on the socket rather than
        # as an exception that would close the conversation.
        if budget is not None:
            budget.note_refused()
        await _refuse("requires_postgres_backend", f"{exc} — this needs the Postgres app-state backend.")
        return None
    except CompanionRefused as refused:
        await _send_companion_refusal(ws, chat_id, refused)
        if client_msg_id:
            await _send_answer_frame(
                ws,
                chat_id,
                {"type": "user_message_nack", "client_msg_id": client_msg_id, "reason": "companion_access"},
            )
        return None
    if budget is not None and content_refusal(composed) is None:
        budget.note_accepted()
    elif budget is not None:
        budget.note_refused()
    if grounded is not None:
        # Verdict, lengths and counts only — a text selection's quote, a
        # pick's keys and rows are content and never enter ``params`` (each
        # kind's ``audit_params`` keeps to that).
        log_safe(
            action="chat.companion_selection",
            resource=f"session:{chat_id}",
            params=grounded.audit_params(chat_id),
        )
    if attached:
        log_safe(
            action="chat.artifact_attached",
            resource=f"session:{chat_id}",
            params={
                "session_id": chat_id,
                "artifact_ids": [item.artifact_id for item in attached],
                "count": len(attached),
            },
        )
    return composed


def _session_agent_block(repo: Any, chat_id: str, sender_email: str) -> tuple[str | None, str | None]:
    from app.auth.run_identity import agent_run_block
    from src.repositories import users_repo

    if repo is None:
        return None, None
    try:
        session = repo.get_session(chat_id)
        agent_id = getattr(session, "agent_id", None) if session is not None else None
        if not agent_id:
            return None, None
        sender = users_repo().get_by_email_ci(sender_email) if sender_email else None
        block = agent_run_block(agents_repo().get_by_id(str(agent_id)), (sender or {}).get("id"))
        return block, str(agent_id)
    except Exception:
        logger.warning("chat: could not check whether the agent of %s is paused", chat_id, exc_info=True)
        return None, None


_PAUSE_RECHECK_S = 30.0


class _PausedAgentCheck:
    def __init__(self, repo: Any, chat_id: str, sender_email: str) -> None:
        self._args = (repo, chat_id, sender_email)
        self._checked_at: float | None = None
        self._owner_block: str | None = None
        self._agent_id: str | None = None

    async def paused(self) -> str | None:
        from app.auth.run_identity import AGENT_PAUSED, agent_is_paused

        now = time.monotonic()
        if self._checked_at is None or now - self._checked_at >= _PAUSE_RECHECK_S:
            block, self._agent_id = await asyncio.to_thread(_session_agent_block, *self._args)
            self._owner_block = None if block == AGENT_PAUSED else block
            self._checked_at = now
        if self._agent_id is not None:
            try:
                if await asyncio.to_thread(agent_is_paused, self._agent_id):
                    return AGENT_PAUSED
            except Exception:
                logger.warning("chat: could not read the pause of agent %s", self._agent_id, exc_info=True)
                return AGENT_PAUSED
        return self._owner_block


async def _refuse_paused_agent_turn(
    ws: WebSocket, chat_id: str, client_msg_id: str | None, kind: str = "agent_owner_deactivated"
) -> None:
    message = (
        "This agent is paused."
        if kind == "agent_paused"
        else "This agent is paused: its owner's account is deactivated."
    )
    err: dict[str, Any] = {
        "type": "error",
        "kind": kind,
        "persisted": False,
        "message": message,
    }
    nack: dict[str, Any] = {"type": "user_message_nack", "reason": kind}
    if client_msg_id:
        err["client_msg_id"] = client_msg_id
        nack["client_msg_id"] = client_msg_id
    await _send_answer_frame(ws, chat_id, err)
    await _send_answer_frame(ws, chat_id, nack)


def _text_about_run(repo: Any, chat_id: str, user_email: str, run_id: Any, text: str) -> str:
    from app.api.chat_session_files import _harvested_entries
    from app.chat import agent_run_cards, run_context

    try:
        run = run_context.run_for_reply(repo, chat_id, user_email, run_id)
        if run is None:
            return text
        names = [
            f["name"]
            for f in agent_run_cards.run_files(
                run.get("session_id"), _harvested_entries(run["session_id"]) if run.get("session_id") else []
            )
        ]
        return run_context.compose(run, names, text)
    except Exception:
        logger.warning("chat: could not attach run %s to a message in %s", run_id, chat_id, exc_info=True)
        return text


def _text_about_day(repo: Any, chat_id: str, user_email: str, raw: Any, text: str) -> str:
    from app.chat import day_context
    from app.instance_config import get_home_dashboard_enabled

    if not get_home_dashboard_enabled():
        return text
    session = repo.get_session(chat_id)
    if session is None or session.user_email != user_email:
        return text
    return day_context.compose(raw, text)


_WORKING_COPY_MESSAGES = {
    "working_copy_invalid": "The diagram's working copy could not be read. Reload the page and send again.",
    "working_copy_unsupported": (
        "This conversation does not take the diagram's working copy. Reload the page and send again."
    ),
    "working_copy_too_large": "This workflow is too large for the designer to read together with your message.",
}


def _text_with_working_copy(repo: Any, chat_id: str, user_email: str, raw: Any, text: str) -> str:
    from app.chat import working_copy

    return working_copy.for_session(repo.get_session(chat_id), user_email, raw, text)


async def _refuse_working_copy(ws: WebSocket, chat_id: str, client_msg_id: str | None, reason: str) -> None:
    err: dict[str, Any] = {
        "type": "error",
        "kind": reason,
        "persisted": False,
        "message": _WORKING_COPY_MESSAGES[reason],
    }
    nack: dict[str, Any] = {"type": "user_message_nack", "reason": reason}
    if client_msg_id:
        err["client_msg_id"] = client_msg_id
        nack["client_msg_id"] = client_msg_id
    await _send_answer_frame(ws, chat_id, err)
    await _send_answer_frame(ws, chat_id, nack)


async def _submit_with_selection(
    ws: WebSocket,
    mgr: Any,
    repo: Any,
    chat_id: str,
    user_email: str,
    text: str,
    raw_selection: Any,
    *,
    client_msg_id: str | None,
    raw_artifacts: Any,
    budget: _RefusalBudget | None,
) -> None:
    from app.chat.artifact_selection_images import SelectionImageStaging

    staging = SelectionImageStaging(user_email, chat_id) if raw_selection is not None else None
    outcome: dict[str, bool] = {}
    try:
        composed = await _compose_user_msg(
            ws,
            repo,
            chat_id,
            user_email,
            text,
            raw_selection,
            client_msg_id=client_msg_id,
            raw_artifacts=raw_artifacts,
            budget=budget,
            images=staging,
        )
        if composed is None:
            return
        await _deliver_user_msg(
            ws, mgr, chat_id, composed, sender_email=user_email, client_msg_id=client_msg_id, outcome=outcome
        )
    finally:
        if staging is not None:
            if outcome.get("persisted"):
                staging.keep()
            await asyncio.shield(asyncio.to_thread(staging.close))


#: How long ``_deliver_user_msg`` keeps asking the manager — a booting sandbox
#: (``SessionNotFound``) or a submit id another producer is still saving under
#: (``UserMessageClaimBusy``) — before answering the submit as not delivered.
_DELIVER_RETRY_ATTEMPTS = 60
_DELIVER_RETRY_SLEEP_S = 0.5
_DELIVER_COMPUTER_WAIT_S = 180.0
_COMPUTER_START_HEARTBEAT_S = 15.0


async def _computer_start_heartbeat(ws: WebSocket, mgr: Any, chat_id: str, stop: asyncio.Event) -> None:
    starting = getattr(mgr, "starting_on_computer", None)
    if not callable(starting):
        return
    while not stop.is_set():
        wait = 0.5
        if starting(chat_id) is True:
            try:
                await _send_answer_frame(ws, chat_id, {"type": "ready", "heartbeat": True, "computer_starting": True})
            except Exception:
                return
            wait = _COMPUTER_START_HEARTBEAT_S
        try:
            await asyncio.wait_for(stop.wait(), wait)
        except TimeoutError:
            continue


async def _deliver_user_msg(
    ws: WebSocket,
    mgr: Any,
    chat_id: str,
    text: str,
    *,
    sender_email: str,
    client_msg_id: str | None,
    outcome: dict[str, bool] | None = None,
) -> None:
    """Hand one ``user_msg`` frame to the manager and answer its fate on the
    SAME socket — shared by the owner's ``ws_stream`` and the co-driver's
    ``/join`` loop so both classify a failure identically (Devin Review on
    #2701). Up to 30 s of ``SessionNotFound`` retries while a sandbox boots;
    a sender-limit refusal already put its frame on the socket; the drain's
    ``ChatShuttingDown`` propagates to the route's close(4512); a failure
    after the persist says so (``persisted: true``); anything else is a
    ``delivery_failed`` the client can retry; sixty misses of the sandbox
    answer ``runner_not_ready`` naming the submit, which was never persisted
    either; a claim held by another producer is waited out the same way and,
    unresolved, answered as ``delivery_failed`` too (never as a duplicate:
    only an existing row is one). A success is acknowledged with ``user_message_ack`` carrying the
    submit's ``client_msg_id`` — the ONE frame the client may take as proof
    this submit was persisted (a later ``runner_ready`` or another turn's
    frames are not). Every one of these answers is private to this socket and
    goes out unsequenced (``_send_answer_frame``).
    """
    waiting_on = "runner"
    attempts_left = _DELIVER_RETRY_ATTEMPTS  # up to 30 s total at 0.5 s ticks
    computer_wait_left = _DELIVER_COMPUTER_WAIT_S
    while attempts_left > 0:
        attempts_left -= 1
        try:
            message_id = await mgr.send_user_message(
                chat_id, text, sender_email=sender_email, client_msg_id=client_msg_id
            )
        except SessionNotFound:
            waiting_on = "runner"
            starting = getattr(mgr, "starting_on_computer", None)
            if computer_wait_left > 0 and callable(starting) and starting(chat_id):
                attempts_left += 1
                computer_wait_left -= _DELIVER_RETRY_SLEEP_S
            await asyncio.sleep(_DELIVER_RETRY_SLEEP_S)
            continue
        except UserMessageClaimBusy:
            # Another producer holds this submit's claim and its row is not
            # committed yet — NOT a duplicate to acknowledge (Devin Review on
            # #2701, round 10). Waited out WITHOUT another send: every send
            # re-runs the sender-limit accounting, and sixty of them for one
            # submit ate the sender's hourly quota and ended in a false
            # refusal (round 11). The poll answers with the row (a real
            # duplicate, acknowledged as such), a released claim (one fresh
            # attempt — a real send, accounted once more), or "busy" until
            # the budget is spent.
            waiting_on = "claim"
            state = "busy"
            while state == "busy" and attempts_left > 0:
                attempts_left -= 1
                await asyncio.sleep(_DELIVER_RETRY_SLEEP_S)
                state = await mgr.poll_busy_claim(chat_id, client_msg_id)
            if state == "landed":
                await _send_answer_frame(
                    ws, chat_id, {"type": "user_message_ack", "client_msg_id": client_msg_id, "duplicate": True}
                )
                return
            if state == "released":
                continue
            break
        except SessionRuntimeUnavailable as exc:
            exc.client_msg_id = client_msg_id or exc.client_msg_id
            if outcome is not None and exc.persisted:
                outcome["persisted"] = True
            raise
        except ChatShuttingDown:
            # Handled by the route's outer try (closes with the dedicated
            # 4512, not the retry-scheduling here).
            raise
        except (ChatTurnQuiescing, ChatOwnedElsewhere):
            raise
        except UserMessagePersistedButUndelivered as exc:
            if outcome is not None:
                outcome["persisted"] = True
            await _answer_delivery_failed(
                ws, chat_id, persisted=True, client_msg_id=exc.client_msg_id, message_id=exc.message_id
            )
            return
        except CompanionRefused as refused:
            # `send_user_message` may spawn/resume the session before its own
            # per-turn gate runs, and THAT refusal is the lifecycle's typed
            # one, not a RuntimeError. Nothing was persisted: same answer as
            # the gate's — the companion frame, then a nack naming the submit
            # — never a `delivery_failed` the client would retry into.
            await _send_companion_refusal(ws, chat_id, refused)
            if client_msg_id:
                await _send_answer_frame(
                    ws,
                    chat_id,
                    {"type": "user_message_nack", "client_msg_id": client_msg_id, "reason": "companion_access"},
                )
            return
        except JobSessionBusy:
            busy_error: dict[str, Any] = {
                "type": "error",
                "kind": "job_session_busy",
                "persisted": False,
                "message": JOB_SESSION_BUSY_MESSAGE,
            }
            if client_msg_id:
                busy_error["client_msg_id"] = client_msg_id
            await _send_answer_frame(ws, chat_id, busy_error)
            if client_msg_id:
                await _send_answer_frame(
                    ws,
                    chat_id,
                    {"type": "user_message_nack", "client_msg_id": client_msg_id, "reason": "job_session_busy"},
                )
            return
        except ContextClearRefused as refused:
            clear_error: dict[str, Any] = {
                "type": "error",
                "kind": "context_clear_refused",
                "reason": refused.code,
                "persisted": False,
                "message": str(refused),
            }
            if client_msg_id:
                clear_error["client_msg_id"] = client_msg_id
            await _send_answer_frame(ws, chat_id, clear_error)
            if client_msg_id:
                await _send_answer_frame(
                    ws,
                    chat_id,
                    {"type": "user_message_nack", "client_msg_id": client_msg_id, "reason": "context_clear_refused"},
                )
            return
        except ConcurrencyCapHit:
            # TEAG-214: `send_user_message` refused to resume an idle/
            # awaiting-answer conversation into a running turn because the
            # sender is already at their cap. The manager already broadcast
            # the `concurrency_cap` error frame to this socket (same shape
            # `chat_errors.js` already renders for the cap) before raising —
            # nothing was persisted, so this only ends the tracking, same as
            # the sender-limit branch below.
            if client_msg_id:
                await _send_answer_frame(
                    ws,
                    chat_id,
                    {"type": "user_message_nack", "client_msg_id": client_msg_id, "reason": "concurrency_cap"},
                )
            return
        except inbound.InboundPublishFailed as exc:
            # The forwarding producer marks the publish failure that came
            # AFTER its persist (the type itself stays what the Slack bot
            # catches); unmarked, the row does not exist.
            persisted_id = getattr(exc, "persisted_message_id", None)
            if outcome is not None and persisted_id is not None:
                outcome["persisted"] = True
            await _answer_delivery_failed(
                ws,
                chat_id,
                persisted=persisted_id is not None,
                client_msg_id=client_msg_id,
                message_id=persisted_id,
            )
            return
        except RuntimeError as exc:
            if str(exc) in SENDER_LIMIT_REASONS:
                # A sender-limit refusal (daily spend, conversation token
                # budget, message rate). The manager already broadcast the
                # ``error`` frame to this socket before raising; letting the
                # exception unwind the handler closed the socket right behind
                # it, so the reader saw the refusal for an instant and then
                # "Disconnected — click the conversation again" (TCRD-291).
                # Nothing was sent, nothing is broken: stay attached — and
                # name the submit the refusal answered, so the client can
                # stop tracking exactly that one (a broadcast runner error
                # carries no such id and must not be taken for an answer).
                if client_msg_id:
                    await _send_answer_frame(
                        ws,
                        chat_id,
                        {
                            "type": "user_message_nack",
                            "client_msg_id": client_msg_id,
                            # A companion refusal is not a budget: named so
                            # the companion page can say "closed", not
                            # "try again tomorrow".
                            "reason": {
                                "companion_access_revoked": "companion_access",
                                "agent_access_revoked": "agent_access",
                                "topic_closed": "topic_closed",
                                "message_too_long": "message_too_long",
                                "message_empty": "message_empty",
                            }.get(str(exc), "sender_limit"),
                        },
                    )
                return
            # Any OTHER RuntimeError — including SandboxCapacityError at
            # attach on the docker provider — was never persisted either, so
            # it gets the same answer as the generic case below.
            await _answer_delivery_failed(ws, chat_id, client_msg_id=client_msg_id)
            return
        except Exception:  # noqa: BLE001 — deliberately broad, see _answer_delivery_failed
            # TEAG-126 / gap B: anything else between receiving this submit
            # and persisting it — an InboundPublishFailed, a DB error out of
            # append_message. Answer on the SAME socket instead of letting
            # uvicorn close it; the traceback is logged by the helper.
            await _answer_delivery_failed(ws, chat_id, client_msg_id=client_msg_id)
            return
        ack: dict[str, Any] = {"type": "user_message_ack"}
        if client_msg_id:
            ack["client_msg_id"] = client_msg_id
        if message_id and outcome is not None:
            outcome["persisted"] = True
        if message_id:
            ack["message_id"] = message_id
        else:
            # The claim dropped this submit as a duplicate of one already
            # persisted (a resend of a restored draft whose original landed
            # after all): acknowledged, but nothing new is on screen for it.
            ack["duplicate"] = True
        await _send_answer_frame(ws, chat_id, ack)
        if message_id:
            try:
                await mgr.announce_user_message(
                    chat_id,
                    text=text,
                    sender_email=sender_email,
                    message_id=message_id,
                    client_msg_id=client_msg_id,
                )
            except Exception:
                logger.warning("user message echo failed for %s", chat_id, exc_info=True)
        return
    # Out of budget — while waiting on the runner or on another producer's claim.
    if waiting_on == "claim":
        # The claim never resolved either way within the wait: the submit is
        # not confirmed persisted, so it is answered as undelivered — the
        # client marks it "Not sent", and a later Resend under the same id is
        # judged afresh (the row's unique index keeps it from landing twice).
        await _answer_delivery_failed(ws, chat_id, client_msg_id=client_msg_id)
        return
    # Sent directly on the WS before any LiveSession exists (so it can't go
    # through ChatManager._broadcast). The submit was never persisted, and
    # the frame says which submit: without the id the client kept waiting on
    # an answer that had already come, the composer empty and the text gone
    # (review on #2701, round 5).
    not_ready: dict[str, Any] = {
        "type": "error",
        "kind": "runner_not_ready",
        "message": "Runner did not become ready within 30 s.",
        "persisted": False,
    }
    if client_msg_id:
        not_ready["client_msg_id"] = client_msg_id
    await _send_answer_frame(ws, chat_id, not_ready)


def _approval_change(frame: dict) -> str:
    from app.switches import switch_value

    change = frame.get("change")
    if not switch_value("quick_choices"):
        return ""
    return change if isinstance(change, str) else ""


async def _steer_on_socket(ws: WebSocket, mgr: ChatManager, chat_id: str, email: str, frame: dict) -> None:
    from app.chat.agent_use import AgentUnavailable
    from app.chat.frames import SteerFrame
    from app.chat.steering import SteeringRefused

    result = {
        "type": "steer_result",
        "client_msg_id": str(frame.get("client_msg_id") or "")[:64],
        "turn_id": str(frame.get("turn_id") or "")[:64],
    }
    try:
        update = SteerFrame.model_validate(frame)
    except ValidationError:
        await _send_answer_frame(ws, chat_id, {**result, "status": "rejected", "reason": "invalid_update"})
        return
    await _send_answer_frame(ws, chat_id, {**result, "status": "requested"})
    try:
        await mgr.steer(chat_id, update.turn_id, update.text, sender_email=email, client_msg_id=update.client_msg_id)
    except SteeringRefused as exc:
        await _send_answer_frame(ws, chat_id, {**result, "status": "rejected", "reason": exc.reason})
    except AgentUnavailable as exc:
        await _send_answer_frame(ws, chat_id, {**result, "status": "rejected", "reason": exc.code, "message": str(exc)})
    except Exception:
        logger.exception("steering delivery failed for chat %s", chat_id)
        await _send_answer_frame(ws, chat_id, {**result, "status": "unconfirmed", "reason": "delivery_unconfirmed"})


def _serialized_chat_socket(ws: WebSocket) -> WebSocket:
    lock = asyncio.Lock()

    async def send(message: Message) -> None:
        early_admission.mark_admission("socket_lock_wait")
        async with lock:
            early_admission.mark_admission("socket_lock_acquired")
            await ws.send(message)
            early_admission.mark_admission("socket_send_done")

    serialized = WebSocket(ws.scope, ws.receive, send)
    serialized.application_state = ws.application_state
    serialized.client_state = ws.client_state
    return serialized


async def _read_during_attach(
    attach: Callable[[], Coroutine[Any, Any, None]], reader: Callable[[], Coroutine[Any, Any, None]]
) -> None:
    reading = asyncio.create_task(reader())
    attaching = asyncio.create_task(attach())
    try:
        done, _pending = await asyncio.wait({reading, attaching}, return_when=asyncio.FIRST_COMPLETED)
        if attaching in done:
            await attaching
            await reading
        else:
            await reading
    finally:
        for task in (reading, attaching):
            if not task.done():
                task.cancel()
        await asyncio.gather(reading, attaching, return_exceptions=True)


def _release_selection_after_admission(staging: SelectionImageStaging, completion: Future[Admission]) -> None:
    def close_after_settlement(settled: Future[Admission]) -> None:
        try:
            try:
                receipt = settled.result() if settled.exception() is None else None
                if receipt is not None and receipt.status == "accepted" and receipt.message_id:
                    staging.keep()
            finally:
                staging.close()
        except Exception:
            logger.exception("admission selection cleanup failed")

    def consume_cleanup(cleanup: asyncio.Future[None]) -> None:
        if not cleanup.cancelled():
            cleanup.exception()

    def settled_on_worker(settled: Future[Admission]) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            close_after_settlement(settled)
        else:
            cleanup = loop.run_in_executor(None, close_after_settlement, settled)
            cleanup.add_done_callback(consume_cleanup)

    completion.add_done_callback(settled_on_worker)


async def _admit_on_socket(
    ws: WebSocket,
    mgr: ChatManager,
    repo: ChatRepository,
    chat_id: str,
    user_email: str,
    frame: dict[str, Any],
    *,
    advertised: bool,
    budget: _RefusalBudget,
    received_ns: int | None = None,
    co_driver: bool = False,
    foreign_driver: bool = False,
) -> None:
    from app.chat.artifact_selection_images import SelectionImageStaging
    from src.repositories import chat_turns_repo

    raw_id = frame.get("client_msg_id")
    client_id = raw_id if isinstance(raw_id, str) and 0 < len(raw_id) <= 128 and raw_id.strip() else None

    async def refuse(reason: str, message: str | None = None) -> None:
        answer: dict[str, Any] = {"type": "user_message_nack", "reason": reason}
        if client_id:
            answer["client_msg_id"] = client_id
        if message:
            answer["message"] = message
        await _send_answer_frame(ws, chat_id, answer)

    if type(frame.get("admission_protocol")) is not int or frame["admission_protocol"] != 1:
        await refuse("invalid_submit")
        return
    raw_text = frame.get("text")
    if client_id is None or not isinstance(raw_text, str) or not raw_text:
        await refuse("invalid_submit")
        return
    if not advertised:
        existing_receipt = (
            await asyncio.to_thread(chat_turns_repo().get_admission_by_client_id, chat_id, client_id, user_email)
            if use_pg()
            else None
        )
        if existing_receipt is None:
            await refuse("early_admission_unavailable")
            return
    text: str = raw_text
    if co_driver and frame.get("selection") is not None:
        await refuse("selection_unsupported")
        return
    from app.chat.context_clear import is_clear_command

    if is_clear_command(text):
        await _deliver_user_msg(ws, mgr, chat_id, text, sender_email=user_email, client_msg_id=client_id)
        return
    dispatch: dict[str, JsonValue] = {
        key: frame[key] for key in ("artifacts", "selection", "reply_to_run_id", "about") if frame.get(key) is not None
    }
    raw_copy = frame.get("working_copy")
    if raw_copy is not None:
        from app.chat import working_copy

        copy = working_copy.parse(raw_copy)
        if copy is None:
            await _refuse_working_copy(ws, chat_id, client_id, "working_copy_invalid")
            return
        dispatch["working_copy"] = working_copy.descriptor(copy)
    try:
        digest = request_digest(text, dispatch)
    except EarlyAdmissionRefused as exc:
        await refuse(exc.reason)
        return
    if foreign_driver:
        try:
            await asyncio.to_thread(mark_driven_by_foreign_principal, chat_id)
        except SourceAccessRefusal:
            await ws.close(code=4403, reason="session_private")
            return
    staging = SelectionImageStaging(user_email, chat_id) if frame.get("selection") is not None else None
    transferred = False
    accepted = False
    saved = False
    timing_token = early_admission.begin_admission_timing(chat_id, client_id, received_ns)

    try:
        existing = (
            await asyncio.to_thread(chat_turns_repo().get_admission_by_client_id, chat_id, client_id, user_email)
            if dispatch
            else None
        )
        if existing is None:
            if frame.get("reply_to_run_id"):
                text = await asyncio.to_thread(
                    _text_about_run, repo, chat_id, user_email, frame["reply_to_run_id"], text
                )
            elif frame.get("about") is not None and frame.get("selection") is None:
                text = await asyncio.to_thread(_text_about_day, repo, chat_id, user_email, frame["about"], text)
            if raw_copy is not None:
                from app.chat.working_copy import WorkingCopyRefused

                try:
                    text = await asyncio.to_thread(_text_with_working_copy, repo, chat_id, user_email, raw_copy, text)
                except WorkingCopyRefused as exc:
                    await _refuse_working_copy(ws, chat_id, client_id, exc.reason)
                    return
            composed = await _compose_user_msg(
                ws,
                repo,
                chat_id,
                user_email,
                text,
                frame.get("selection"),
                client_msg_id=client_id,
                raw_artifacts=frame.get("artifacts"),
                budget=budget,
                images=staging,
            )
            if composed is None:
                return
            text = composed
        selection = dispatch.get("selection")
        if isinstance(selection, dict):
            dispatch["selection"] = {"target": selection["target"]} if "target" in selection else {}
        early_admission.mark_admission("compose_done")
        for attempt in range(_DELIVER_RETRY_ATTEMPTS):
            try:
                receipt = await mgr.admit_user_message(
                    chat_id,
                    text,
                    sender_email=user_email,
                    client_msg_id=client_id,
                    request_digest=digest,
                    dispatch_options=dispatch,
                )
                break
            except UserMessageClaimBusy:
                if attempt + 1 == _DELIVER_RETRY_ATTEMPTS:
                    await ws.close(code=1013, reason="admission_pending")
                    return
                await asyncio.sleep(_DELIVER_RETRY_SLEEP_S)
        else:
            return
        if receipt.status not in {"accepted", "duplicate"}:
            await refuse(receipt.status)
            return
        early_admission.mark_admission("service_returned")
        saved = True
        accepted = receipt.status == "accepted" and receipt.message_id is not None
        if accepted and staging is not None:
            staging.keep()
        answer: dict[str, Any] = {
            "type": "user_message_ack",
            "client_msg_id": client_id,
            "state": (
                receipt.outcome or ("queued" if receipt.exec_state == "pending" else "running")
                if receipt.exec_state is not None
                else "saved"
            ),
        }
        if receipt.message_id:
            answer["message_id"] = receipt.message_id
        if receipt.turn_id:
            answer["turn_id"] = receipt.turn_id
        if receipt.status == "duplicate":
            answer["duplicate"] = True
        try:
            early_admission.mark_admission("ack_begin")
            await _send_answer_frame(ws, chat_id, answer)
            early_admission.mark_admission("ack_sent")
            if accepted and receipt.message_id:
                try:
                    await mgr.announce_user_message(
                        chat_id,
                        text=text,
                        sender_email=user_email,
                        message_id=receipt.message_id,
                        client_msg_id=client_id,
                    )
                except Exception:
                    logger.warning("user message echo failed for %s", chat_id, exc_info=True)
        finally:
            mgr.schedule_pending_dispatch(chat_id)
    except AdmissionInterrupted as exc:
        if staging is not None:
            transferred = True
            _release_selection_after_admission(staging, exc.completion)
        raise
    except EarlyAdmissionRefused as exc:
        await refuse(exc.reason)
    except CompanionRefused as exc:
        await _send_companion_refusal(ws, chat_id, exc)
        await refuse("companion_access")
    except JobSessionBusy:
        await refuse("job_session_busy")
    except (ChatShuttingDown, ChatTurnQuiescing, ChatOwnedElsewhere):
        raise
    except RuntimeError as exc:
        if str(exc) in SENDER_LIMIT_REASONS:
            refusal = content_refusal(text)
            await refuse(str(exc), refusal["message"] if refusal is not None else None)
        elif not saved:
            await _answer_delivery_failed(ws, chat_id, client_msg_id=client_id)
        else:
            raise
    except Exception:
        if saved:
            raise
        await _answer_delivery_failed(ws, chat_id, client_msg_id=client_id)
    finally:
        early_admission.end_admission_timing(timing_token)
        if staging is not None and not transferred:
            await asyncio.shield(asyncio.to_thread(staging.close))


@router.websocket("/sessions/{chat_id}/stream")
async def ws_stream(ws: WebSocket, chat_id: str, ticket: str, last_seq: int = 0):
    try:
        consumed = _consume_session_ticket(ticket)
    except CoordinationUnavailable:
        await ws.close(code=4503, reason="coordination_unavailable")
        return
    if consumed is None or consumed[0] != chat_id:
        await ws.close(code=4401, reason="invalid_or_expired_ticket")
        return
    chat_id_v, user_email, by_person, by_agent = consumed

    await ws.accept()
    mgr: ChatManager = ws.app.state.chat_manager
    try:
        admission_advertised = mgr.early_admission_available()
    except ChatShuttingDown:
        await ws.close(code=4512, reason="chat_shutting_down")
        return
    if admission_advertised:
        ws = _serialized_chat_socket(ws)
    pause_check = _PausedAgentCheck(getattr(ws.app.state, "chat_repo", None), chat_id_v, user_email)
    await pause_check.paused()
    # CRITICAL fix (2026-07-18): wrap ws in a GapReplayGate and seat the
    # GATE as the live sink (via attach() below) BEFORE computing the
    # gap-replay/full_refresh decision — see _flush_gap_replay's docstring
    # for why the seat must happen first.
    gate = GapReplayGate(ws)

    refusal_budget = _RefusalBudget()

    async def reader_loop() -> None:
        try:
            while True:
                frame = await ws.receive_json()
                received_ns = time.monotonic_ns()
                kind = frame.get("type")
                if kind == "user_msg":
                    if "admission_protocol" in frame:
                        await _admit_on_socket(
                            ws,
                            mgr,
                            ws.app.state.chat_repo,
                            chat_id_v,
                            user_email,
                            frame,
                            advertised=admission_advertised,
                            received_ns=received_ns,
                            budget=refusal_budget,
                        )
                        continue
                    # The client may send ``user_msg`` as soon as the WS is
                    # TCP-open, but ``attach()`` hasn't necessarily finished
                    # ``_spawn_runner`` (sandbox creation can take ~5 s),
                    # so ``live[chat_id]`` may not exist yet. Wait briefly
                    # for ``attach`` to populate it before raising — without
                    # this, an early ``user_msg`` triggers SessionNotFound,
                    # ws_stream closes the WS with 4404, and the user sees
                    # "Disconnected" before the runner has a chance to boot.
                    text = frame.get("text") if isinstance(frame.get("text"), str) else ""
                    # #1973: an opaque per-submit id from the client. The
                    # manager records it only once the message is persisted, so
                    # the retry below still covers a booting sandbox while a
                    # genuine re-delivery of the same submit can never land a
                    # second copy of the question in the transcript. Absent on
                    # an older client — the manager treats that as today.
                    raw_cmid = frame.get("client_msg_id")
                    client_msg_id = raw_cmid[:128] if isinstance(raw_cmid, str) and raw_cmid else None
                    blocked = await pause_check.paused()
                    if blocked:
                        await _refuse_paused_agent_turn(ws, chat_id_v, client_msg_id, blocked)
                        continue
                    if frame.get("reply_to_run_id") and isinstance(text, str):
                        text = await asyncio.to_thread(
                            _text_about_run,
                            ws.app.state.chat_repo,
                            chat_id_v,
                            user_email,
                            frame.get("reply_to_run_id"),
                            text,
                        )
                    elif frame.get("about") is not None and frame.get("selection") is None and isinstance(text, str):
                        text = await asyncio.to_thread(
                            _text_about_day, ws.app.state.chat_repo, chat_id_v, user_email, frame.get("about"), text
                        )
                    if frame.get("working_copy") is not None:
                        from app.chat.working_copy import WorkingCopyRefused

                        try:
                            text = await asyncio.to_thread(
                                _text_with_working_copy,
                                ws.app.state.chat_repo,
                                chat_id_v,
                                user_email,
                                frame["working_copy"],
                                text,
                            )
                        except WorkingCopyRefused as exc:
                            await _refuse_working_copy(ws, chat_id_v, client_msg_id, exc.reason)
                            continue
                    # Ask Agnes (C3): a companion page's staged quote rides
                    # as `selection`; grounded server-side or the frame is
                    # refused (`_compose_user_msg`). The composer's
                    # "+ → Artifact" chips ride as `artifacts` (PR D),
                    # resolved as the sender or the frame is refused the
                    # same way. Absent on every other client — the text
                    # goes through untouched.
                    await _submit_with_selection(
                        ws,
                        mgr,
                        ws.app.state.chat_repo,
                        chat_id_v,
                        user_email,
                        text,
                        frame.get("selection"),
                        client_msg_id=client_msg_id,
                        raw_artifacts=frame.get("artifacts"),
                        budget=refusal_budget,
                    )
                elif kind == "steer":
                    await _steer_on_socket(ws, mgr, chat_id_v, user_email, frame)
                elif kind == "cancel":
                    outcome = await _cancel_on_socket(ws, mgr, chat_id_v, user_email)
                    await _send_answer_frame(ws, chat_id_v, {"type": "cancel_result", "outcome": outcome})
                elif kind == "approval_decision":
                    rid = frame.get("request_id")
                    dec = frame.get("decision")
                    if isinstance(rid, str) and rid and dec in APPROVAL_DECISIONS:
                        try:
                            await mgr.deliver_approval_decision(
                                chat_id_v,
                                rid,
                                dec,
                                sender_email=user_email,
                                by_person=by_person,
                                by_agent=by_agent,
                                change=_approval_change(frame),
                            )
                        except SessionNotFound:
                            pass
                elif kind == "question_answer":
                    # AskUserQuestion card answer. Only answers/dismissed are
                    # accepted from a client — the manager hardens the dict
                    # and the "unattended" resolution is manager-originated
                    # only, so it cannot be forged over a WebSocket.
                    rid = frame.get("request_id")
                    answers = frame.get("answers")
                    dismissed = bool(frame.get("dismissed"))
                    if isinstance(rid, str) and rid and (dismissed or isinstance(answers, dict)):
                        try:
                            delivery = await mgr.deliver_question_answer(
                                chat_id_v,
                                rid,
                                answers=answers if isinstance(answers, dict) else None,
                                dismissed=dismissed,
                                sender_email=user_email,
                            )
                        except SessionNotFound:
                            pass
                        else:
                            await _notify_question_answer_refusal(ws, chat_id_v, rid, delivery)
                elif kind == "ping":
                    await _send_answer_frame(
                        ws, chat_id_v, {"type": "pong", "turn_in_flight": mgr.is_turn_in_flight(chat_id_v)}
                    )
        except WebSocketDisconnect:
            return
        except RuntimeError:
            # A sink send failed first (the client closed right after a
            # frame, e.g. `cancel` then close on a preview Restart), which
            # flips Starlette's state to DISCONNECTED; the next receive then
            # raises RuntimeError("WebSocket is not connected") instead of
            # WebSocketDisconnect. Same disconnect, so the same exit — any
            # other RuntimeError is a real fault and propagates.
            if WebSocketState.DISCONNECTED in (ws.application_state, ws.client_state):
                return
            raise

    async def attach_and_replay() -> None:
        await mgr.attach(chat_id_v, gate)
        await _flush_gap_replay(ws, gate, mgr, chat_id_v, last_seq)
        from app.chat.steering import steering_supported

        supported = await asyncio.to_thread(steering_supported, mgr, ws.app.state.chat_repo, chat_id_v, user_email)
        await _send_answer_frame(ws, chat_id_v, {"type": "ready", "steering_supported": supported})

    computer_stop = asyncio.Event()
    computer_heartbeat = asyncio.create_task(_computer_start_heartbeat(ws, mgr, chat_id_v, computer_stop))
    try:
        if admission_advertised:
            await _send_answer_frame(ws, chat_id_v, {"type": "admission_ready", "protocol": 1})
            await _read_during_attach(attach_and_replay, reader_loop)
        else:
            await attach_and_replay()
            await reader_loop()
    except SessionRuntimeUnavailable as exc:
        await _close_session_runtime_unavailable(ws, chat_id_v, exc)
    except SessionNotFound:
        await ws.close(code=4404, reason="session_not_found")
    except (SandboxRunnerError, SandboxRunnerUnavailable, SandboxCapacityError) as exc:
        logger.warning("chat sandbox could not start chat_id=%s error_type=%s", chat_id_v, type(exc).__name__)
        await ws.close(code=WS_CLOSE_SANDBOX_START_FAILED, reason="sandbox_start_failed")
    except CompanionRefused as refused:
        # An `artifact-companion` that cannot be made live (spawn, resume,
        # takeover, reconnect — Ask Agnes phase 2, B6). Told on the socket
        # first, then a DEDICATED close: chat.js lists this code with the
        # rejections it never retries, so the reader sees "closed" instead
        # of three silent reconnects into the same refusal (a generic 1011).
        await _close_companion_refused(ws, chat_id_v, refused)
    except ChatShuttingDown:
        # The lifespan's session drain (#2480) has armed — at attach, or
        # re-raised from reader_loop's own send retry above. A dedicated
        # code rather than letting this unwind into uvicorn's generic 1011:
        # chat.js maps 4512 to "the server is draining, keep the draft, no
        # silent reconnect" (TEAG-126 / gap B) instead of the ordinary
        # dropped-connection retry, which would just retry into the same
        # drain.
        await ws.close(code=4512, reason="chat_shutting_down")
    except ChatTurnQuiescing:
        await ws.close(code=1013, reason="chat_turn_quiescing")
    except ChatOwnedElsewhere:
        await ws.close(code=1013, reason="chat_owned_elsewhere")
    except TakeoverDeferred:
        await ws.close(code=1013, reason="takeover_deferred")
    finally:
        computer_stop.set()
        await computer_heartbeat
        await mgr.detach_sink(chat_id_v, gate)


@router.websocket("/sessions/{session_id}/join")
async def ws_join(ws: WebSocket, session_id: str, ticket: str, last_seq: int = 0):
    """WebSocket join route for co-drive participants.

    A participant who obtained a ticket via POST /api/chat/{id}/join-ticket
    OR via the web client's own POST /api/chat/sessions/{id}/ticket (see
    ``reissue_ticket``) connects here to join a co-session.  The route:

      1. Consumes the short-lived opaque ticket (same coordination-backed
         ticket mechanism as ws_stream) to recover (session_id, participant_email).
      2. Re-verifies that the email is a live (left_at IS NULL) participant
         of the session (SR-9: membership re-verified at WS connect time,
         not just at ticket issuance).
      3. Calls ``mgr.add_sink(session_id, gate, participant_email,
         replay_history=False, ensure_live=True)``, which spawns/resumes/
         takes over the session if it isn't already live (the participant
         may open before the owner ever has) and fans new frames out to the
         joiner alongside the primary sink — WITHOUT replaying persisted
         history, since the web client already loaded it via
         ``GET /sessions/{id}/messages`` before opening this socket
         (review on #2466: the old unconditional replay duplicated
         every existing message).

    This is the ONLY path that calls add_sink for web co-drive joiners.
    The primary owner always connects via ws_stream (which calls attach).
    """
    try:
        consumed = _consume_session_ticket(ticket)
    except CoordinationUnavailable:
        await ws.close(code=4503, reason="coordination_unavailable")
        return
    if consumed is None or consumed[0] != session_id:
        await ws.close(code=4401, reason="invalid_or_expired_ticket")
        return
    _session_id_v, participant_email, participant_is_person, participant_is_agent = consumed

    mgr: ChatManager = ws.app.state.chat_manager
    repo = ws.app.state.chat_repo

    # SR-9: re-verify live participant membership at WS connect time.
    # The ticket was issued at join-ticket time (SR-9 verified there too),
    # but the participant may have left between ticket issuance and WS connect.
    parts = repo.get_session_participants(session_id)
    if not any(p.user_email == participant_email and p.left_at is None for p in parts):
        await ws.close(code=4403, reason="not_a_live_participant")
        return
    joined = repo.get_session(session_id)
    if joined is not None and getattr(joined, "private_since", None) is not None:
        await ws.close(code=4403, reason="session_private")
        return
    drives_for_someone_else = joined is None or (joined.user_email or "").lower() != participant_email.lower()

    await ws.accept()
    try:
        admission_advertised = mgr.early_admission_available()
    except ChatShuttingDown:
        await ws.close(code=4512, reason="chat_shutting_down")
        return
    if admission_advertised:
        ws = _serialized_chat_socket(ws)
    # CRITICAL fix (2026-07-18): same seat-before-replay gate as ws_stream
    # (see _flush_gap_replay's docstring), using the verified session_id
    # (consumed[0] already checked == session_id above).
    gate = GapReplayGate(ws)

    refusal_budget = _RefusalBudget()
    pause_check = _PausedAgentCheck(getattr(ws.app.state, "chat_repo", None), session_id, participant_email)
    await pause_check.paused()

    async def joiner_reader_loop() -> None:
        try:
            while True:
                frame = await ws.receive_json()
                received_ns = time.monotonic_ns()
                kind = frame.get("type")
                if kind == "user_msg":
                    if "admission_protocol" in frame:
                        await _admit_on_socket(
                            ws,
                            mgr,
                            repo,
                            session_id,
                            participant_email,
                            frame,
                            advertised=admission_advertised,
                            received_ns=received_ns,
                            budget=refusal_budget,
                            co_driver=True,
                            foreign_driver=drives_for_someone_else,
                        )
                        continue
                    text = frame.get("text") if isinstance(frame.get("text"), str) else ""
                    # Same per-submit idempotency key as ws_stream (#1973) — a
                    # co-driver's client reloads and reconnects exactly like the
                    # owner's does.
                    raw_cmid = frame.get("client_msg_id")
                    client_msg_id = raw_cmid[:128] if isinstance(raw_cmid, str) and raw_cmid else None
                    blocked = await pause_check.paused()
                    if blocked:
                        await _refuse_paused_agent_turn(ws, session_id, client_msg_id, blocked)
                        continue
                    if frame.get("selection") is not None:
                        # A companion is never co-driven, so a co-driver's
                        # `selection` has nothing to ground against: the
                        # same refusal the owner's socket gives a plain
                        # session, never a silent strip.
                        nack: dict[str, Any] = {"type": "user_message_nack", "reason": "selection_unsupported"}
                        if client_msg_id:
                            nack["client_msg_id"] = client_msg_id
                        await _send_answer_frame(ws, session_id, nack)
                        continue
                    # A co-driver's "+ → Artifact" chips are resolved as
                    # the CO-DRIVER (their own grants, never the owner's):
                    # the block only names identifiers, and the owner's
                    # sandbox reads each artifact under the owner's own
                    # access when the agent gets to it.
                    composed = await _compose_user_msg(
                        ws,
                        ws.app.state.chat_repo,
                        session_id,
                        participant_email,
                        text,
                        None,
                        client_msg_id=client_msg_id,
                        raw_artifacts=frame.get("artifacts"),
                        budget=refusal_budget,
                    )
                    if composed is None:
                        continue
                    if drives_for_someone_else:
                        try:
                            await asyncio.to_thread(mark_driven_by_foreign_principal, session_id)
                        except SourceAccessRefusal:
                            await ws.close(code=4403, reason="session_private")
                            return
                    await _deliver_user_msg(
                        ws, mgr, session_id, composed, sender_email=participant_email, client_msg_id=client_msg_id
                    )
                elif kind == "steer":
                    await _send_answer_frame(
                        ws,
                        session_id,
                        {
                            "type": "steer_result",
                            "client_msg_id": str(frame.get("client_msg_id") or "")[:64],
                            "status": "rejected",
                            "reason": "human_owner_required",
                        },
                    )
                elif kind == "cancel":
                    outcome = await _cancel_on_socket(ws, mgr, session_id, participant_email)
                    await _send_answer_frame(ws, session_id, {"type": "cancel_result", "outcome": outcome})
                elif kind == "approval_decision":
                    # Co-drive participants may approve: they can already
                    # steer the session (arbitrary user messages), so this
                    # is no escalation. Same validation as ws_stream.
                    rid = frame.get("request_id")
                    dec = frame.get("decision")
                    if isinstance(rid, str) and rid and dec in APPROVAL_DECISIONS:
                        try:
                            await mgr.deliver_approval_decision(
                                session_id,
                                rid,
                                dec,
                                sender_email=participant_email,
                                by_person=participant_is_person,
                                by_agent=participant_is_agent,
                            )
                        except SessionNotFound:
                            pass
                elif kind == "question_answer":
                    # Co-drive participants may answer questions for the same
                    # reason they may approve. Same validation as ws_stream.
                    rid = frame.get("request_id")
                    answers = frame.get("answers")
                    dismissed = bool(frame.get("dismissed"))
                    if isinstance(rid, str) and rid and (dismissed or isinstance(answers, dict)):
                        try:
                            delivery = await mgr.deliver_question_answer(
                                session_id,
                                rid,
                                answers=answers if isinstance(answers, dict) else None,
                                dismissed=dismissed,
                                sender_email=participant_email,
                            )
                        except SessionNotFound:
                            pass
                        else:
                            await _notify_question_answer_refusal(ws, session_id, rid, delivery)
                elif kind == "ping":
                    await _send_answer_frame(
                        ws, session_id, {"type": "pong", "turn_in_flight": mgr.is_turn_in_flight(session_id)}
                    )
        except WebSocketDisconnect:
            return
        except RuntimeError:
            if WebSocketState.DISCONNECTED in (ws.application_state, ws.client_state):
                return
            raise

    async def attach_and_replay() -> None:
        # add_sink appends the gate to live.sinks. SR-9: raises PermissionError
        # if participant left between accept() and add_sink(); close with 4403
        # in that case.
        #
        # replay_history=False: this route's web client already loaded history
        # via GET /sessions/{id}/messages before opening this socket (the same
        # reason attach()'s _seat_sink never replays it either) — add_sink's
        # legacy persisted-history replay is for callers with no such REST
        # step (Slack cross-surface); leaving it on here duplicated every
        # existing message (review on #2466).
        #
        # ensure_live=True: a participant may open a shared session before its
        # owner ever has, in which case add_sink's ordinary "already live or
        # 404" contract closed the socket 4404 even though the co-drive
        # backend fully supports a cold start here — this runs the same
        # spawn/resume/take-over decision tree attach() uses (review on
        # #2466).
        await mgr.add_sink(session_id, gate, participant_email, replay_history=False, ensure_live=True)
        await _flush_gap_replay(ws, gate, mgr, session_id, last_seq)

    try:
        if admission_advertised:
            await _send_answer_frame(ws, session_id, {"type": "admission_ready", "protocol": 1})
            await _read_during_attach(attach_and_replay, joiner_reader_loop)
        else:
            await attach_and_replay()
            await joiner_reader_loop()
    except SessionRuntimeUnavailable as exc:
        await _close_session_runtime_unavailable(ws, session_id, exc)
    except PermissionError:
        await ws.close(code=4403, reason="not_a_live_participant")
    except CompanionRefused as refused:
        # Same dedicated close as ws_stream: the join route seats through
        # the same spawn/resume tree.
        await _close_companion_refused(ws, session_id, refused)
    except ChatShuttingDown:
        # Same dedicated close as ws_stream (TEAG-126): the drain refused a
        # co-driver's message; chat.js keeps the draft and skips the silent
        # reconnect instead of retrying straight into the drain.
        await ws.close(code=4512, reason="chat_shutting_down")
    except ChatTurnQuiescing:
        await ws.close(code=1013, reason="chat_turn_quiescing")
    except ChatOwnedElsewhere:
        await ws.close(code=1013, reason="chat_owned_elsewhere")
    except SessionNotFound:
        await ws.close(code=4404, reason="session_not_found")
    finally:
        # Mirror ws_stream: a departed joiner must not leave a dead sink in
        # live.sinks — it would block the last-sink detach (linger→pause)
        # policy until the idle reaper. No-op if add_sink never seated it.
        await mgr.detach_sink(session_id, gate)
