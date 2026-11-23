"""Agent-as-API multi-turn sessions — `POST /api/v1/agents/{slug}/sessions`
+ `POST/GET/DELETE /api/v1/sessions/{id}` + `POST /api/v1/sessions/{id}/cancel`
(V1b Task 4, `docs/superpowers/specs/2026-07-21-agent-profiles-and-agent-api
-design.md` §3). Split out of `app/api/agent_runtime.py` (which owns the
one-shot `/responses` + `/jobs` runtime) to keep each router focused.

Where the one-shot runtime spawns a fresh headless session per call, this
router exposes the underlying multi-turn chat primitive directly: create a
session bound to an agent, stream one turn at a time as Server-Sent Events
in the AG-UI vocabulary (`app.api.agent_sse`), read history, cancel an
in-flight turn, or archive the session.

Auth: session routes have no `{slug}` in their path, so
`require_agent_runtime_principal` (agent_runtime.py) cannot guard them, and
`require_session_token` (app/auth/dependencies.py) rejects every PAT flavor
outright — it would kill the agent-PAT flow this surface must support (per
`app.auth.pat_resolver`'s `_AGENT_PAT_ALLOWED_PREFIXES`, agent PATs ARE
allowed against `/api/v1/sessions/*`). `require_session_principal` below is
the session-scoped auth dependency built for this router: resolve the
session's owning agent, then allow the agent's owner, the session's OWN
creator (C2.3, shared-agent runtime — a grantee driving a session they
themselves started against a shared agent), or an agent PAT bound to that
exact agent — anything else is `404`, never `403`, so a non-owner can't
distinguish "session exists, not yours" from "session doesn't exist".

The exact AG-UI wire format `_event_stream` below produces (event order,
lifecycle balance, gap-free `id:` sequencing) is a contract — see
`tests/test_agent_sse_contract.py` for the canned-frame golden test that
locks it down independent of this router's own FastAPI/manager plumbing.

SSE stream lifecycle: one `StreamingSink` (`app.chat.streaming_sink`) is
attached per `POST .../messages` call — a fresh attach/detach pair per
turn, which is also what makes `RUN_STARTED` (emitted once per `attach()`,
see `ChatManager._seat_sink`) appear exactly once per turn rather than once
per reconnect: there is no persistent WS connection here to reconnect. A
client that disconnects mid-stream does NOT cancel the turn — `finally:
detach_sink()` only removes this one sink; the runner keeps running and
burns budget until it finishes, crashes, or `POST .../cancel` is called
explicitly. A turn that never emits a terminal frame (`RUN_FINISHED`/
`RUN_ERROR`) would otherwise hang the response forever; `_IDLE_TIMEOUT_S`
bounds the wait between frames and forces a terminal `RUN_ERROR` instead.

While waiting the response emits a `: keepalive` SSE comment every
`_SSE_HEARTBEAT_S` — transport liveness for proxies and the CLI's 320 s read
timeout, never runner progress. A turn holding a human-input card stretches
its idle allowance to that card's own `timeout_seconds` plus `_HITL_GRACE_S`,
tracked per `request_id` so overlapping cards each keep their own deadline,
and never shortened below `_IDLE_TIMEOUT_S`.

Concurrency: a per-session turn lock (`coordination().lease_acquire`, the
same primitive `app.api.chat`'s WS ticket store and `app.chat.routing`'s
routing leases use) rejects a second concurrent `POST .../messages` for the
same session with `409 {"code": "turn_in_flight"}` rather than racing two
turns onto the same runner.

The lease is RENEWED every `_TURN_LOCK_RENEW_S` while the response is open,
because the TTL is wall-clock and the runner's idle watchdog pauses during a
human-input gate — an interactive turn can legitimately outlive `_TURN_LOCK_
TTL_S`. An UNCERTAIN renewal (the coordination
backend was unavailable, so ownership is unknown) does not end the stream on
its own — it is retried every tick, and only once the lease would ACTUALLY
have lapsed (`_TURN_LOCK_RENEW_GRACE_S` past the last successful renewal)
does the stream end with `RUN_ERROR{code: "lease_lost"}`. A renewal the
backend answers with `False` is different: that PROVES the lease is no longer
ours, so the stream ends with the same `lease_lost` immediately, with no
grace at all — otherwise a competitor that acquired the freed lease would run
a second turn alongside this one. Closing the stream at that point
does not itself stop the runner — same as any other client disconnect, the
runner keeps running and burning budget, and a competitor's `POST .../
messages` can now legitimately start a second turn on it, since the
exclusivity the lock represented is genuinely gone by then. A caller that
wants the run itself to stop must still call `POST .../cancel`.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import logging
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any, Literal

import duckdb
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from fastapi.responses import RedirectResponse, StreamingResponse
from pydantic import BaseModel, Field, field_validator
from pydantic_core import PydanticCustomError

from app.api.agent_runtime import AgentRuntimePrincipal, concurrency_cap_detail, require_agent_creation_principal
from app.api.agent_sse import SSE_TERMINAL_TYPES, frame_to_agui, sse_bytes
from app.auth.access import can_access, require_agent_profiles_enabled
from app.auth.dependencies import _get_db, get_current_user, refuse_driving_another_session
from app.auth.pat_resolver import agent_id_from_request
from app.auth.session_principal import PRINCIPAL_TYPES
from app.chat.agent_conversations import (
    DEFAULT_PAGE_SIZE,
    MAX_PAGE_SIZE,
    is_agent_thread,
    refuse_agent_thread,
)
from app.chat.artifact_chat import is_artifact_bound
from app.chat.context_clear import ContextClearRefused, is_clear_command
from app.chat.manager import (
    APPROVAL_DECISIONS,
    CANCEL_TURN_CHANGED,
    SENDER_LIMIT_REASONS,
    ChatManager,
    ConcurrencyCapHit,
    Delivery,
    SessionNotFound,
    SessionRuntimeUnavailable,
    session_refusal_detail,
    get_current_chat_manager,
    is_blank_message,
)
from app.chat.streaming_sink import StreamingSink
from app.chat.structured_output import schema_directive
from app.chat.types import Surface
from app.coordination.base import CoordinationUnavailable
from app.coordination.factory import coordination
from app.instance_config import chat_message_max_chars
from app.logging_config import request_id_var
from app.resource_types import ResourceType
from src.audit_helpers import log_safe
from src.object_store import object_store
from src.repositories import agent_artifacts_repo, agents_repo, chat_message_repo, chat_session_repo
from src.source_access import session_audience
from src.source_access.session_origin import (
    mark_driven_by_agent_pat,
    mark_driven_by_foreign_principal,
    origin_for_request,
)
from src.voice.instructions import InstructionAccessDenied, InstructionsUnavailable

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v1",
    tags=["agent-sessions"],
    dependencies=[Depends(require_agent_profiles_enabled)],
)

HISTORY_ROW_LIMIT = 500

#: Per-session in-flight-turn lease. TTL is a ceiling only — the lease is
#: released explicitly in the streaming generator's `finally` on every exit
#: path (success, error, idle-timeout, client disconnect); the TTL just
#: bounds how long a crashed request (never reaching `finally`, e.g. the
#: worker process itself dying) can wedge the session.
_TURN_LOCK_PREFIX = "agent-session-turn:"
_TURN_LOCK_TTL_S = 600

#: Bound on the wait between successive frames from the sink. A turn that
#: never emits a terminal frame (runner wedged, crashed without a `done`/
#: `error`/`cancelled` broadcast) would otherwise hang the HTTP response
#: forever — this forces a terminal RUN_ERROR instead.
_IDLE_TIMEOUT_S = 300.0

#: How often the in-flight turn's lease is renewed while the SSE response is
#: open. `_TURN_LOCK_TTL_S` is wall-clock and was never renewed, while the
#: runner's idle watchdog PAUSES during a human-input gate — so an interactive
#: turn can legitimately outlive the TTL and a competing POST would then be
#: admitted onto the same runner. Well under the TTL so a couple of missed
#: ticks (a slow event loop, a coordination blip) do not lose the lease
#: (spec Decision 6). This check runs once per tick UNCONDITIONALLY — a turn
#: that streams frames faster than `_SSE_HEARTBEAT_S` never has a quiet tick,
#: and gating renewal on "no frame arrived this tick" would silently starve
#: renewal for the entire duration of such a turn (review finding 1).
_TURN_LOCK_RENEW_S = 60.0

#: Grace period, in seconds, that UNCERTAIN renewals are tolerated before the
#: turn is actually ended with `lease_lost`. It applies to exactly one failure
#: mode: the coordination backend was unavailable, so whether we still hold
#: the lease is UNKNOWN. That case is retried on every subsequent tick rather
#: than aborting immediately; the stream only gives up once this many seconds
#: have passed since the last *successful* renewal (or since the lease was
#: originally acquired, if none has succeeded yet) — i.e. once the lease,
#: measured from the last point we know we held it, would actually have
#: lapsed. Derived from (and equal to) `_TURN_LOCK_TTL_S`: ending sooner would
#: give up exclusivity the lease still provably grants us; a single
#: coordination blip must not abort a live turn while nine-plus minutes of
#: provable validity remain.
#:
#: It does NOT apply to a `lease_renew(...) -> False`. That return is PROOF
#: the lease expired, was released, or now belongs to another holder
#: (`app/coordination/base.py::lease_renew`) — exclusivity is already gone at
#: that instant, and another `POST .../messages` can acquire the free lease
#: and start a second turn on the same runner. Granting the grace there kept
#: the old stream running for up to the full TTL alongside it (Devin review,
#: "Lost lease permits concurrent turns"), which is the exact overlap the
#: lease exists to prevent, so a confirmed loss ends the stream on the spot.
_TURN_LOCK_RENEW_GRACE_S = _TURN_LOCK_TTL_S

#: `_renew_turn_lease`'s three-valued result. The distinction between
#: "provably lost" and "unknown" is load-bearing — see the grace period above.
_RENEW_OK = "ok"
_RENEW_LOST = "lost"
_RENEW_UNAVAILABLE = "unavailable"

#: How often the stream wakes while waiting for a frame, and therefore how
#: often a `: keepalive` comment goes out. Comfortably inside the CLI's 320 s
#: SSE read timeout (`cli/client.py::_SSE_READ_TIMEOUT_S`) and inside any
#: sane proxy idle timeout. A comment is TRANSPORT liveness only and never
#: counts as runner progress — it does not touch the idle allowance
#: (spec Decision 7).
_SSE_HEARTBEAT_S = 15.0

#: The keepalive comment itself — a wire-level contract (spec Decision 7,
#: `docs/api-reference.md`), so it gets a name like every other constant on
#: this surface rather than a bare literal at the yield site (review
#: finding 5). A valid SSE comment line: `:` followed by text, terminated by
#: a blank line so it forms one complete (empty) record.
_SSE_KEEPALIVE = b": keepalive\n\n"

#: Slack allowed on top of a pending card's own `timeout_seconds` before the
#: stream gives up on it. The gate resolves the card at its timeout and the
#: resolution then has to travel manager -> sink -> here; 30 s covers that
#: hop without letting a runner that died mid-card hang the response
#: indefinitely. Worst case a stalled runner holding a card is detected
#: `timeout_seconds + 30` s late — bounded, and by construction.
_HITL_GRACE_S = 30.0


def _idle_allowance(deadlines: dict[str, float], now: float) -> float:
    """How long this stream may go without a frame, right now.

    `max(_IDLE_TIMEOUT_S, latest pending deadline - now)` — never SHORTER
    than the default window: a card whose deadline has already passed (its
    resolution is in flight, or was lost) must not tighten the timeout below
    what a card-free turn gets.
    """
    if not deadlines:
        return _IDLE_TIMEOUT_S
    return max(_IDLE_TIMEOUT_S, max(deadlines.values()) - now)


def _track_pending_request(deadlines: dict[str, float], event: dict, now: float) -> None:
    """Record or retire one human-input card's monotonic deadline.

    Keyed by `request_id` rather than a single "a card is open" flag, so two
    OVERLAPPING cards (an approval raised while a question is still pending)
    each keep their own deadline and retiring one does not shorten the other.
    A card with no usable `timeout_seconds` falls back to the default idle
    window rather than to no bound at all.
    """
    request_id = event.get("request_id")
    if not isinstance(request_id, str) or not request_id:
        return
    # `.get`, not `["type"]`: the docstring advertises tolerance of
    # malformed payloads, and `request_id` is already guarded defensively
    # above — indexing `type` directly would raise `KeyError` on a
    # hand-built or future caller's dict that omits it (review finding 4).
    etype = event.get("type")
    if etype in ("APPROVAL_REQUEST", "QUESTION_REQUEST"):
        timeout = event.get("timeout_seconds")
        seconds = (
            float(timeout) if isinstance(timeout, (int, float)) and not isinstance(timeout, bool) else _IDLE_TIMEOUT_S
        )
        deadlines[request_id] = now + seconds + _HITL_GRACE_S
    elif etype in ("APPROVAL_RESOLVED", "QUESTION_RESOLVED"):
        deadlines.pop(request_id, None)


async def _renew_turn_lease(lock_key: str, lock_holder: str) -> str:
    """Extend this turn's lease, iff we still hold it. Returns `_RENEW_OK`,
    `_RENEW_LOST`, or `_RENEW_UNAVAILABLE`.

    `lease_renew` is declared on `CoordinationBackend` and implemented by both
    backends, so no re-acquire fallback is needed. Off the event loop
    (`asyncio.to_thread`) because the Redis backend does network I/O
    synchronously — the same treatment `app/coordination/leases.py` gives it.

    The two failure modes are deliberately NOT collapsed into one `False`.
    `lease_renew(...) -> False` is a fact about ownership — the lease expired,
    was released, or another holder has it — so exclusivity is already gone
    (`_RENEW_LOST`). `CoordinationUnavailable` is a transport failure that
    says nothing about ownership (`_RENEW_UNAVAILABLE`). The CALLER (the
    `_event_stream` tick loop) ends the stream immediately on the first
    `_RENEW_LOST` and applies `_TURN_LOCK_RENEW_GRACE_S` only to
    `_RENEW_UNAVAILABLE`.

    Only `CoordinationUnavailable` is caught here — anything else is a bug
    (wrong argument types, a broken backend refactor) and must propagate
    rather than being silently swallowed into a client-visible `lease_lost`.
    """
    try:
        renewed = await asyncio.to_thread(coordination().lease_renew, lock_key, lock_holder, ttl_s=_TURN_LOCK_TTL_S)
    except CoordinationUnavailable:
        logger.warning("agent-session turn lease renewal unavailable for %s", lock_key, exc_info=True)
        return _RENEW_UNAVAILABLE
    return _RENEW_OK if renewed else _RENEW_LOST


class CreateAgentSessionBody(BaseModel):
    """Empty today — no prompt is sent at creation time (that's the first
    `POST .../messages` call). A distinct model (rather than accepting no
    body) leaves room to grow (e.g. an initial `title`) without a breaking
    change to the request shape."""


class SendSessionMessageBody(BaseModel):
    input: str
    #: Structured-output request — `{"type": "json_schema", "schema": {...}}`.
    #: V1b Task 7 wires PROMPT-STEERING here (`schema_directive()`'s text is
    #: appended to `input` below, same as the one-shot `/responses` route —
    #: see `app.chat.structured_output`'s module docstring), but deliberately
    #: NOT post-hoc validation of the streamed answer.
    #:
    #: Task 7 scope decision: `/responses` validates synchronously because it
    #: already holds the final `answer` string before building its one JSON
    #: response body, so a schema violation can become a clean `422` in the
    #: same request/response cycle (C13). This route is fundamentally
    #: different — `_event_stream` below has already sent a `200` and started
    #: streaming AG-UI events by the time a terminal frame (and thus the full
    #: answer) exists; there is no HTTP status left to change to `422`, and
    #: inventing a new terminal SSE event type (or repurposing `RUN_ERROR`)
    #: for "the run succeeded but its output didn't match your schema" is a
    #: real design question (does the client still get the raw answer? does
    #: `GET /sessions/{id}` need a `schema_valid` flag on the message row?)
    #: that deserves its own task rather than a rushed fit here. Deferred,
    #: not forgotten — filed as a natural Task 7 follow-up.
    response_format: dict[str, Any] | None = None

    #: Opt-in interactivity (spec Decision 2). When true, THIS request's
    #: `StreamingSink` advertises `supports_approvals`, so an approval or
    #: question raised during the turn is treated as attended and reaches the
    #: caller as an `APPROVAL_REQUEST`/`QUESTION_REQUEST` event instead of
    #: being auto-resolved as `unattended`. Attended-ness is still DERIVED
    #: from the attached sinks on every read (`ChatManager._approval_attended`)
    #: and never latched: if this client disconnects while a card is pending,
    #: the sink is pruned and the card resolves as `unattended` immediately —
    #: an answer route exists, but no grace period is promised (Decision 3).
    #: Default false keeps today's behavior byte-for-byte.
    interactive: bool = False

    @field_validator("input")
    @classmethod
    def _non_empty(cls, v: str) -> str:
        if is_blank_message(v):
            raise ValueError("input must be non-empty")
        max_chars = chat_message_max_chars()
        if len(v) > max_chars:
            raise PydanticCustomError(
                "message_too_long",
                "Message exceeds {max_chars} characters; upload longer documents as files",
                {"max_chars": max_chars},
            )
        return v


class ApprovalDecisionBody(BaseModel):
    """`POST /api/v1/sessions/{id}/approvals/{request_id}`.

    `decision` is deliberately an unvalidated `str | None` here rather than
    a `Literal`/enum type: an unknown value and a missing one are the SAME
    caller mistake, and the route answers both with one `400
    invalid_decision` instead of splitting them across `400` and pydantic's
    own `422` (which is what a `Literal` field would introduce, reversing
    that decision). The OpenAPI schema still names the accepted values via
    `description`/`examples` (final review, deferred item) so a generated
    client or a reader of the spec sees them, without pydantic validating
    against them.
    """

    decision: str | None = Field(
        default=None,
        description="One of 'allow', 'allow_session', 'deny'. Any other value (or a missing field) is a 400 "
        "invalid_decision — deliberately not enum-validated, see the class docstring.",
        examples=["allow", "allow_session", "deny"],
    )


class QuestionAnswerBody(BaseModel):
    """`POST /api/v1/sessions/{id}/questions/{request_id}` — exactly one of
    `answers` or `dismissed: true`; both or neither is `400 invalid_answer`.

    `answers` is not bounded here: `ChatManager._harden_question_answers`
    already coerces it to at most 8 str->str pairs (key <= 2000, value <=
    4000) before anything reaches the sandbox's stdin, and the runner's
    QuestionGate revalidates with the same rules. Re-implementing the caps
    at the edge would be a second copy free to drift from the one that
    actually gates the write.
    """

    answers: dict[str, Any] | None = None
    dismissed: bool | None = None


class SessionRuntimePrincipal:
    """Resolved (user, agent, session) triple for one `/api/v1/sessions/{id}/...` call.

    ``agent`` is ``None`` exactly when ``session.agent_id is None`` — a SOLO
    agent-less session (Slack DM, headless ``run_one_shot`` without an agent, a
    web row created before ``_resolve_agent_id`` landed). Every route that
    reads ``principal.agent`` must handle that; the only one that cannot
    proceed without an agent is the memory write, which answers `409
    no_agent` (`app/api/agent_memory.py`).
    """

    def __init__(self, user: dict, agent: dict | None, session: Any) -> None:
        self.user = user
        self.agent = agent
        self.session = session


def _require_main_conversation_audience(session: Any, agent: dict, user: dict, pat_agent_id: str | None) -> None:
    if pat_agent_id is not None or session.user_email != user["email"]:
        raise HTTPException(status_code=404, detail={"code": "session_not_found"})
    runnable = agents_repo().get_runnable_by_slug(user["id"], agent["id"])
    if runnable is None or runnable["id"] != agent["id"] or runnable.get("deleted_at") is not None:
        raise HTTPException(status_code=404, detail={"code": "session_not_found"})


def require_session_principal(
    session_id: str,
    request: Request,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> SessionRuntimePrincipal:
    """Auth dependency for every `/api/v1/sessions/{id}/...` route.

    A co-session (`SessionPrincipal`) credential carries no single owner
    identity — hard-denied, same posture as
    `require_agent_runtime_principal`. Every other failure (session
    missing, agent missing/deleted, wrong caller, agent PAT bound to a
    DIFFERENT agent than this session's) collapses to the SAME `404` —
    never `403` — so a non-owner request can't distinguish "no such
    session" from "not yours".

    Access (C2.3, shared-agent runtime): the agent's OWNER may always drive
    any session bound to their agent; a non-owner may drive only the
    session THEY THEMSELVES created (`session.user_email == user["email"]`
    — set server-side at creation time by `ChatManager.create_session`,
    never client-suppliable). Deliberately narrower than "any current
    grantee of this agent": a runnable grant lets a user START their own
    sessions against a shared agent (gated at creation by
    `require_agent_runtime_principal`'s `get_runnable_by_slug` check), not
    read or drive a DIFFERENT grantee's session.

    Once identity is established, re-check the `ResourceType.CHAT` grant —
    the same check `require_agent_runtime_principal` applies for
    `/agents/{slug}/sessions` and `/responses` (`can_access(..., "chat")`).
    Sessions can outlive the grant that let their owner create them (a
    revoked group membership doesn't retroactively delete existing
    sessions), so without this re-check a caller whose CHAT grant was
    pulled after session creation could keep driving `/messages` forever.
    `403 chat_access_denied` here matches what `/responses` returns for the
    same condition.

    Agent-less sessions (spec 2026-09-15): a SOLO session with ``agent_id
    IS NULL`` — a Slack DM, a headless ``run_one_shot`` without an agent, a
    web row created before ``_resolve_agent_id`` landed — is driveable by
    its CREATOR (``session.user_email == user["email"]``), with
    ``principal.agent = None``. Three exclusions come first and are not
    negotiable: a CO-session (different authority model — the broker mints a
    participant-intersection JWT), an agent PAT (an agent credential must
    never drive a session outside its binding, and ``/api/v1/sessions/`` is
    in ``_AGENT_PAT_ALLOWED_PREFIXES``), and any non-creator. No default
    agent is substituted and no persona/memories are materialized: the
    runtime keeps running the session exactly as the web/Slack/headless
    surface ran it.
    """
    if isinstance(user, PRINCIPAL_TYPES):
        raise HTTPException(status_code=404, detail={"code": "session_not_found"})

    session = chat_session_repo().get_session(session_id)
    if session is None or getattr(session, "channel_thread_id", None):
        raise HTTPException(status_code=404, detail={"code": "session_not_found"})

    pat_agent_id = agent_id_from_request(request)

    if session.agent_id is None:
        # SOLO agent-less session: the creator, and only the creator, may
        # drive it. Ordered deliberately — a co-session and an agent PAT are
        # refused BEFORE the creator comparison, so neither can be reached by
        # a caller who happens to also be the creator.
        if session.is_co_session:
            raise HTTPException(status_code=404, detail={"code": "session_not_found"})
        if pat_agent_id is not None:
            raise HTTPException(status_code=404, detail={"code": "session_not_found"})
        if session.user_email != user["email"]:
            raise HTTPException(status_code=404, detail={"code": "session_not_found"})
        agent: dict | None = None
    else:
        agent = agents_repo().get_by_id(session.agent_id)
        if agent is None or agent.get("deleted_at") is not None:
            raise HTTPException(status_code=404, detail={"code": "session_not_found"})
        if is_agent_thread(session):
            _require_main_conversation_audience(session, agent, user, pat_agent_id)
        elif pat_agent_id is not None:
            if pat_agent_id != agent["id"]:
                raise HTTPException(status_code=404, detail={"code": "session_not_found"})
        elif agent["owner_user_id"] != user["id"] and session.user_email != user["email"]:
            raise HTTPException(status_code=404, detail={"code": "session_not_found"})

    if not can_access(user["id"], ResourceType.CHAT.value, "chat", conn):
        raise HTTPException(status_code=403, detail={"code": "chat_access_denied"})

    principal = SessionRuntimePrincipal(user=user, agent=agent, session=session)
    if pat_agent_id is not None and getattr(session, "knowledge_repository_touched_at", None) is not None:
        raise HTTPException(status_code=404, detail={"code": "session_not_found"})
    if getattr(session, "private_since", None) is not None and (
        _drives_someone_elses_session(principal) or session_audience.hidden_under_view_as(session, user)
    ):
        raise HTTPException(status_code=404, detail={"code": "session_not_found"})
    return principal


def require_driving_session_principal(
    request: Request,
    principal: SessionRuntimePrincipal = Depends(require_session_principal),
) -> SessionRuntimePrincipal:
    refuse_driving_another_session(request, principal.user, principal.session.id)
    if agent_id_from_request(request) is not None:
        mark_driven_by_agent_pat(principal.session.id)
    elif _drives_someone_elses_session(principal):
        mark_driven_by_foreign_principal(principal.session.id)
    return principal


def _drives_someone_elses_session(principal: SessionRuntimePrincipal) -> bool:
    from src.repositories import users_repo

    driver = str(principal.user.get("id") or "")
    email = principal.session.user_email
    creator = None
    if email:
        users = users_repo()
        creator = users.get_by_email(email) or users.get_by_email_ci(email)
    return not driver or not creator or str(creator.get("id") or "") != driver


@router.post("/agents/{slug}/sessions", status_code=201)
async def create_agent_session(
    slug: str,
    body: CreateAgentSessionBody,
    request: Request,
    principal: AgentRuntimePrincipal = Depends(require_agent_creation_principal),
) -> dict:
    user, agent = principal.user, principal.agent
    manager = get_current_chat_manager()
    if manager is None:
        raise HTTPException(status_code=503, detail={"code": "chat_disabled"})
    # This endpoint's contract — "run as THIS agent" — holds on every
    # provider: the native ones read the persona/memories the manager
    # materializes into the session workspace, and the embedded kai-agent
    # engine receives the same three artifacts in its workspace tarball
    # (`app/api/kai.py::_agent_workspace_members`) with a scoped agent's tool
    # authority enforced live at `/api/kai/mcp` (`_mint_mcp_access_token`).
    # The 503 guard that used to refuse self-credentialed providers here
    # predates both halves and must not come back — a static test pins that.
    try:
        session = await manager.create_session(
            user_email=user["email"],
            surface=Surface.API,
            agent_id=agent["id"],
            origin=await asyncio.to_thread(origin_for_request, request, user),
        )
    except ConcurrencyCapHit as exc:
        raise HTTPException(status_code=429, detail=concurrency_cap_detail(exc)) from exc
    except InstructionAccessDenied as exc:
        raise HTTPException(status_code=403, detail={"code": exc.code, "message": str(exc)}) from exc
    except InstructionsUnavailable as exc:
        raise HTTPException(status_code=503, detail={"code": exc.code, "message": exc.message}) from exc
    except RuntimeError as exc:
        # `ChatManager.create_session` raises this specific message when
        # `chat.enabled` is false at the config level — normally unreachable
        # since `get_current_chat_manager()` is already None in that case
        # (app/main.py only starts the manager when chat.enabled=true), but
        # guard it defensively rather than let it fall through to the
        # catch-all 500 handler. Same `503 chat_disabled` the `manager is
        # None` branch above (and app/api/chat.py's `_get_manager`) returns.
        if str(exc) != "chat.enabled is false":
            raise
        raise HTTPException(status_code=503, detail={"code": "chat_disabled"}) from exc
    log_safe(
        user_id=user["id"],
        action="agent.session.create",
        resource=f"session:{session.id}",
        params={"agent_id": agent["id"]},
    )
    return {"session_id": session.id}


async def _cancel_turn_on_lease_loss(manager: Any, session_id: str, turn_id: str | None) -> bool:
    """Stop the runner this stream started, but ONLY if it is still running
    that same turn. Returns whether the cancel was issued.

    Closing the stream alone left the original runner going while a new lease
    holder started a second turn on the same session — the overlap the lease
    exists to prevent, one layer down (Devin review round 4). The runner is
    per SESSION, not per request, so an unconditional cancel here would kill
    whatever is running — including the NEW holder's turn, which is precisely
    the turn that is legitimately entitled to that runner. `turn_id` is the
    discriminator: the manager mints one per turn (`LiveSession.turn_id`), we
    captured ours when this turn was sent, and a mismatch means the runner has
    already moved on to someone else's work.

    `turn_id is None` (no live session on this process — the runner is on
    another gateway, or already gone) is left alone for the same reason: there
    is nothing here to prove ownership of.
    """
    if turn_id is None:
        return False
    logger.warning("agent-session %s lost its turn lease — cancelling the runner it started", session_id)
    outcome = None
    with contextlib.suppress(Exception):
        # Best-effort: the stream is ending with `lease_lost` either way, and
        # a cancel that cannot be delivered (gateway gone, publish failed)
        # must not turn into a 500 on a response that is already streaming.
        #
        # The turn id goes INTO the cancel rather than being checked here
        # first: `ChatManager.cancel` compares it while holding the runner's
        # `_stdin_lock`, which is the same lock a replacement turn holds while
        # installing its own id. Checking out here and cancelling after left a
        # window in which the replacement took the lock and was cancelled in
        # place of ours (Devin review round 5).
        outcome = await manager.cancel(session_id, expected_turn_id=turn_id)
    if outcome == CANCEL_TURN_CHANGED:
        logger.info(
            "agent-session %s lost its turn lease, but the runner had already moved on — nothing cancelled",
            session_id,
        )
        return False
    return outcome is not None


async def _renew_until_lost(
    lock_key: str,
    lock_holder: str,
    lost: asyncio.Event,
    acquired_at: float,
) -> None:
    """Hold this turn's lease from the moment it is acquired until the stream
    that owns it ends.

    Its OWN task, started with the stream and cancelled when the stream exits
    (Devin review round 7). Renewal used to ride the stream's tick loop, which
    only runs between yields — so a slow consumer (transport backpressure, a
    client that stops reading) suspended the generator at a `yield` and nothing
    renewed until it came back. Past `_TURN_LOCK_TTL_S` the lease lapses and a
    competitor is admitted onto the same session, which is the exact overlap
    the lease exists to prevent, caused by nothing worse than a slow reader.

    Sets `lost` when the turn is no longer ours — on the first PROOF
    (`_RENEW_LOST`), or once an unreachable backend has left the lease
    unrenewed for `_TURN_LOCK_RENEW_GRACE_S`. The stream notices at its next
    tick and ends with `RUN_ERROR{code: "lease_lost"}`; ending it from here
    would mean yielding from a task that does not own the generator.

    `acquired_at` is when `lease_acquire` returned, and the grace deadline is
    measured from it — not from whenever this task happened to start. The TTL
    runs from acquisition, while `attach()` and `send_user_message()` (a
    sandbox spawn, a stdin round trip) sit between that moment and the first
    byte of the response: anchoring the clock later meant an unreachable
    backend could leave the real lease expired, and a competitor admitted onto
    the same session, while this stream still believed it was inside its grace
    (Devin review round 8). This task is therefore also STARTED at acquisition,
    by the route, rather than by the generator.
    """
    loop = asyncio.get_running_loop()
    last_renew_ok_at = acquired_at
    while not lost.is_set():
        try:
            await asyncio.wait_for(lost.wait(), timeout=_TURN_LOCK_RENEW_S)
            return  # the stream ended, or the loss is already known
        except TimeoutError:
            pass
        renew = await _renew_turn_lease(lock_key, lock_holder)
        now = loop.time()
        if renew == _RENEW_OK:
            last_renew_ok_at = now
        elif renew == _RENEW_LOST or now - last_renew_ok_at >= _TURN_LOCK_RENEW_GRACE_S:
            lost.set()
            return


async def _event_stream(
    manager: Any,
    session_id: str,
    sink: StreamingSink,
    lock_key: str,
    lock_holder: str,
    turn_id: str | None = None,
    lease_lost: asyncio.Event | None = None,
    renewer: asyncio.Task | None = None,
) -> AsyncIterator[bytes]:
    """SSE body generator: drain `sink`, mapping each frame to an AG-UI
    event, until a terminal event or an idle timeout. Always detaches the
    sink and releases the turn lock on the way out — success, error, or a
    client disconnect (Starlette cancels this generator's task when the
    connection drops, which surfaces here as `GeneratorExit`/cancellation
    at whichever `await` is in flight; the `finally` still runs).

    ONE pending `aiter.__anext__()` task is kept across ticks and awaited with
    `asyncio.wait` (which leaves an unfinished task alone) rather than
    `asyncio.wait_for` (which CANCELS it on timeout). An unshielded
    `__anext__` cancelled mid-wait closes the async generator underneath it,
    which would end the stream every time a tick fired with no frame in hand.

    The renewal check below runs UNCONDITIONALLY once per tick — never nested
    inside the "no frame arrived" branch. A turn that streams frames faster
    than `_SSE_HEARTBEAT_S` has no quiet tick at all, and gating renewal on
    "no frame this tick" would silently starve renewal for its entire
    duration (review finding 1) — the exact admission race Decision 6 exists
    to close.
    """
    aiter = sink.__aiter__()
    loop = asyncio.get_running_loop()
    pending: asyncio.Task | None = None
    last_frame_at = loop.time()
    # Renewal runs in its own task (`_renew_until_lost`) rather than on this
    # loop's ticks: this generator is suspended for as long as a slow consumer
    # takes to accept a chunk, and a lease that is only renewed between yields
    # can lapse behind such a consumer (Devin review round 7). This loop only
    # READS the outcome.
    #
    # The route hands both in, because the task starts at lease ACQUISITION —
    # ahead of attach and the first message, which is time the lease is
    # already ticking (round 8). A caller that does not (the direct-drive
    # tests) gets one anchored here instead.
    if lease_lost is None or renewer is None:
        lease_lost = asyncio.Event()
        renewer = asyncio.ensure_future(
            _renew_until_lost(lock_key, lock_holder, lease_lost, asyncio.get_running_loop().time())
        )
    # Open human-input cards, keyed by request_id -> monotonic deadline
    # (`_track_pending_request`). Stretches the idle allowance while a card
    # is open; never shortens it below `_IDLE_TIMEOUT_S` (spec Decision 7).
    pending_requests: dict[str, float] = {}
    try:
        while True:
            if pending is None:
                pending = asyncio.ensure_future(aiter.__anext__())
            now = loop.time()
            # Both the wait and the idle check below measure elapsed time
            # from `last_frame_at`, so the allowance must be anchored to the
            # SAME reference point rather than to `now` — `_track_pending_
            # request` already stamped each deadline relative to the
            # `last_frame_at` in effect when that card's frame arrived
            # (:512). Anchoring the allowance to `now` here instead would
            # make it shrink at the same rate `now - last_frame_at` grows,
            # so the idle check would fire at the MIDPOINT of the card's
            # window rather than at its actual deadline (review finding 1).
            allowance = _idle_allowance(pending_requests, last_frame_at)
            wait_s = min(_SSE_HEARTBEAT_S, max(0.0, last_frame_at + allowance - now))
            done, _ = await asyncio.wait({pending}, timeout=wait_s)
            now = loop.time()

            if renewer.done() and not renewer.cancelled():
                # A renewal that raised something other than
                # `CoordinationUnavailable` is a BUG (wrong argument types, a
                # broken backend refactor), and moving renewal off this loop
                # must not turn it into a task exception nobody retrieves.
                # Re-raised here, on the stream's own stack, exactly as it
                # surfaced before the renewer had its own task.
                renew_error = renewer.exception()
                if renew_error is not None:
                    raise renew_error

            if lease_lost.is_set():
                # The renewer proved the turn is no longer ours (or an
                # unreachable backend outlasted the grace). This stream stops
                # now — and the runner it started is cancelled with it, but
                # only while it is still running OUR turn
                # (`_cancel_turn_on_lease_loss`): the runner is per session, so
                # a new holder's turn must never be killed by the loser of the
                # lease.
                await _cancel_turn_on_lease_loss(manager, session_id, turn_id)
                yield sse_bytes(
                    {"type": "RUN_ERROR", "message": "turn lease lost", "code": "lease_lost"},
                    None,
                )
                break

            if not done:
                # Same reference-point fix as the `wait_s` computation above:
                # `last_frame_at`, not `now` (review finding 1).
                if now - last_frame_at >= _idle_allowance(pending_requests, last_frame_at):
                    yield sse_bytes(
                        {"type": "RUN_ERROR", "message": "stream idle timeout", "code": "idle_timeout"},
                        None,
                    )
                    break
                # Transport liveness only — `last_frame_at` is untouched, so
                # this never resets the idle allowance (spec Decision 7).
                yield _SSE_KEEPALIVE
                continue
            task, pending = pending, None
            try:
                frame = task.result()
            except StopAsyncIteration:
                break
            except TimeoutError:
                # `main`'s guard: a sink that raises its own idle timeout out
                # of `__anext__` ends the stream with the same terminal record
                # this loop's own idle check produces.
                yield sse_bytes(
                    {"type": "RUN_ERROR", "message": "stream idle timeout", "code": "idle_timeout"},
                    None,
                )
                break
            last_frame_at = loop.time()
            frame_turn = frame.get("turn_id")
            if turn_id is not None and frame_turn is not None and frame_turn != turn_id:
                # Another turn's output: the runner is still finishing a turn
                # that was sent before ours (its stream idle-timed out and
                # released the lease; the turn itself runs on), and our
                # message waits behind it. Its answer and `done` are not this
                # request's to return. It still proves the runner is working
                # towards our turn, so the idle clock above is reset.
                continue
            event = frame_to_agui(frame)
            if event is None:
                continue
            _track_pending_request(pending_requests, event, last_frame_at)
            yield sse_bytes(event, frame.get("id"))
            # Re-stamped after the yield returns: the idle clock should
            # measure time waiting on the SINK, not time a slow consumer
            # spent parked on this yield (review finding 10).
            last_frame_at = loop.time()
            if event["type"] in SSE_TERMINAL_TYPES:
                break
    finally:
        # The renewer outlives nothing: its whole purpose is to hold the lease
        # while this stream is open, and the lease is released just below.
        lease_lost.set()
        renewer.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await renewer
        if pending is not None:
            pending.cancel()
            # Drain the cancellation here rather than leaving it scheduled —
            # an unretrieved cancelled task (or an unretrieved exception from
            # one that raced to completion) is exactly the "Task was
            # destroyed but it is pending" / "exception was never retrieved"
            # shutdown noise review finding 4 flags. This is cleanup only:
            # any outcome here must not mask why the generator is exiting.
            # Narrowed to (CancelledError, Exception) rather than bare
            # BaseException: a real interpreter-shutdown signal (e.g.
            # KeyboardInterrupt) must still propagate out of cleanup, not be
            # swallowed silently (Task 6 re-review).
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await pending
        # The sink's own async generator (`sink.__aiter__()`) is otherwise
        # left suspended at its `yield` on every non-StopAsyncIteration exit
        # path, relying on GC/asyncgen-finalizer hooks to close it. Close it
        # explicitly instead (finding 4).
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await aiter.aclose()
        try:
            await manager.detach_sink(session_id, sink)
        finally:
            try:
                # `asyncio.shield` (final review Minor 13, comment narrowed
                # per NEW-D): this `finally` can itself run inside an
                # already-cancelled context (the generator's `aclose()`
                # path), and a bare `await` there would raise
                # `CancelledError` BEFORE the release call ever runs —
                # leaving the session locked for the lease's full TTL (up to
                # 600s) instead of releasing it immediately. `shield` does
                # NOT guarantee the release has finished by the time this
                # `except` below runs — only that it keeps executing
                # independently in the background even if THIS coroutine is
                # cancelled while awaiting it, which is what `CancelledError`
                # surfacing here actually means: the cancellation reached us
                # before the shielded release completed, and the release
                # continues unobserved (fire-and-forget) from this point.
                await asyncio.shield(asyncio.to_thread(coordination().lease_release, lock_key, lock_holder))
            except CoordinationUnavailable:
                # Best-effort: the lease then just expires on its own TTL —
                # matches `_renew_turn_lease`'s narrow-catch treatment of the
                # same failure mode (finding 8).
                logger.warning("agent-session turn lease release unavailable for %s", lock_key, exc_info=True)
            except asyncio.CancelledError:
                # This coroutine's own cancellation, surfaced once shielding
                # can no longer defer it further. Swallowed here, not
                # re-raised: we are already inside a `finally` during
                # teardown, there is nothing further in this coroutine left
                # to cancel, and the shielded release keeps running to its
                # own conclusion regardless of what we do here.
                pass


def _refuse_companion(principal: SessionRuntimePrincipal) -> None:
    """An artifact-bound conversation — an `artifact-companion`, or an
    `artifact-discuss` one bound to the artifact's chat settings (#2983) —
    lives on the interactive web surface only (Ask Agnes phase 2, B4): a
    turn or an affirmative continuation driven through this API by a token
    would bypass its human-in-the-loop posture. The route's own non-leak
    404, so a caller learns nothing about what kind of session they named."""
    if is_artifact_bound(principal.session):
        raise HTTPException(status_code=404, detail={"code": "session_not_found"})


@router.post("/sessions/{session_id}/messages")
async def post_session_message(
    session_id: str,
    body: SendSessionMessageBody,
    request: Request,
    principal: SessionRuntimePrincipal = Depends(require_driving_session_principal),
) -> StreamingResponse:
    from app.api.agent_runtime import refuse_paused_agent

    refuse_paused_agent(getattr(principal, "agent", None), (getattr(principal, "user", None) or {}).get("id"))
    _refuse_companion(principal)
    manager = get_current_chat_manager()
    if manager is None:
        raise HTTPException(status_code=503, detail={"code": "chat_disabled"})

    lock_key = f"{_TURN_LOCK_PREFIX}{session_id}"
    lock_holder = uuid.uuid4().hex
    if not coordination().lease_acquire(lock_key, lock_holder, ttl_s=_TURN_LOCK_TTL_S):
        raise HTTPException(status_code=409, detail={"code": "turn_in_flight"})

    # Renewal starts HERE, not when the response body starts iterating: the
    # TTL runs from this instant, while `attach()` (a sandbox spawn) and
    # `send_user_message()` sit between it and the first byte. Starting the
    # renewer later left that window unrenewed and its grace clock anchored to
    # the wrong moment (Devin review round 8).
    lease_lost = asyncio.Event()
    renewer = asyncio.ensure_future(
        _renew_until_lost(lock_key, lock_holder, lease_lost, asyncio.get_running_loop().time())
    )

    async def _release_lease() -> None:
        """Stop renewing, then let the lease go — in that order, so nothing
        re-extends a lease this request has finished with."""
        lease_lost.set()
        renewer.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await renewer
        coordination().lease_release(lock_key, lock_holder)

    sink = StreamingSink(supports_approvals=body.interactive)
    try:
        if is_agent_thread(principal.session):
            await manager.renew_conversation_segment(session_id)
        await manager.attach(session_id, sink)
    except SessionRuntimeUnavailable as exc:
        await _release_lease()
        raise HTTPException(
            status_code=409, detail={"code": exc.code, "message": str(exc), **session_refusal_detail(exc)}
        ) from exc
    except SessionNotFound:
        # attach() raised before seating the sink (see its docstring: every
        # branch that seats the sink returns immediately after) — nothing to
        # detach.
        await _release_lease()
        raise HTTPException(status_code=404, detail={"code": "session_not_found"})
    except Exception:
        await _release_lease()
        raise

    effective_input = body.input
    if body.response_format is not None and not is_clear_command(body.input):
        effective_input = f"{body.input}\n\n{schema_directive(body.response_format)}"

    if lease_lost.is_set():
        # The renewer already proved the lease lost while attach() ran (a
        # sandbox spawn can outlast a lapsed lease): a competitor may hold the
        # session by now, so this request must not put a turn on its runner.
        try:
            await manager.detach_sink(session_id, sink)
        finally:
            await _release_lease()
        raise HTTPException(status_code=409, detail={"code": "turn_in_flight"})

    try:
        output_kwargs = {"response_format": body.response_format} if body.response_format is not None else {}
        await manager.send_user_message(
            session_id, effective_input, sender_email=principal.user["email"], **output_kwargs
        )
    except ContextClearRefused as exc:
        try:
            await manager.detach_sink(session_id, sink)
        finally:
            await _release_lease()
        raise HTTPException(
            status_code=409, detail={"code": exc.code, "message": str(exc), **session_refusal_detail(exc)}
        ) from exc
    except ConcurrencyCapHit as exc:
        # TEAG-214: this send would have resumed an idle/awaiting-answer
        # session into a running turn while the sender is already at their
        # cap — same refusal `create_agent_session` answers on a fresh
        # create, translated the same way (429, structured detail) rather
        # than left to fall into the generic 500 below.
        try:
            await manager.detach_sink(session_id, sink)
        finally:
            await _release_lease()
        raise HTTPException(status_code=429, detail=concurrency_cap_detail(exc)) from exc
    except RuntimeError as exc:
        try:
            await manager.detach_sink(session_id, sink)
        finally:
            await _release_lease()
        reason = str(exc)
        if reason == "agent_access_revoked":
            raise HTTPException(status_code=404, detail={"code": "session_not_found"}) from exc
        if reason == "topic_closed":
            raise HTTPException(status_code=409, detail={"code": "topic_closed"}) from exc
        if reason in SENDER_LIMIT_REASONS:
            status = 422 if reason in ("message_too_long", "message_empty") else 429
            raise HTTPException(status_code=status, detail={"code": reason}) from exc
        if isinstance(exc, SessionRuntimeUnavailable):
            raise HTTPException(
                status_code=409, detail={"code": exc.code, "message": str(exc), **session_refusal_detail(exc)}
            ) from exc
        raise
    except Exception:
        # Unlike attach() above, the sink IS seated by this point (attach()
        # already returned successfully) — leaving it attached would leak it
        # in `live.sinks` forever (undrained queue, skewed linger/pause
        # lifecycle). Detach before releasing the lock and re-raising.
        try:
            await manager.detach_sink(session_id, sink)
        finally:
            await _release_lease()
        raise

    log_safe(
        user_id=principal.user["id"],
        action="agent.session.message",
        resource=f"session:{session_id}",
        params={"chars": len(effective_input), "agent_id": principal.session.agent_id},
    )

    request_id = request_id_var.get() or uuid.uuid4().hex
    # Captured now, with no await since the send, so it is THIS request's
    # turn (the last delivered) — which may still be queued behind a turn the
    # runner has not finished. The stream uses it to skip other turns' frames,
    # and the lease-loss path names it in its cancel.
    turn_id = manager.current_turn_id(session_id) if hasattr(manager, "current_turn_id") else None

    return StreamingResponse(
        _event_stream(manager, session_id, sink, lock_key, lock_holder, turn_id, lease_lost, renewer),
        media_type="text/event-stream",
        headers={"x-request-id": request_id},
    )


def _answer_response(result: Delivery) -> dict:
    """The `202` body both answer routes return.

    `delivered` is ACCEPTANCE — "the runner's stdin or the control stream took
    it" — never "the decision was applied": the manager cannot prove a runner
    is still parked on that request (spec Decision 4). `reason` appears only
    when the outcome carries one (`unknown_request`).

    `reason: "already_answered"` means another answer to the same card was
    delivered first, from this or another surface; this one was not sent.

    `outcome: "failed"` means NOT CONFIRMED, not "nothing happened": it covers
    both a destination that rejected the id outright (`reason:
    "unknown_request"`) and a write/publish this server could not confirm
    within its internal bound — a timed-out write may already have been
    applied inside the sandbox (see `_STDIN_DELIVERY_TIMEOUT_S`'s docstring in
    `app.chat.manager`). Treat the card as unresolved until the matching
    `APPROVAL_RESOLVED`/`QUESTION_RESOLVED` event arrives on the SSE stream;
    do not re-POST the same decision on a `failed` outcome.
    """
    if result.reason == "idempotency_key_reused":
        raise HTTPException(status_code=409, detail={"code": "idempotency_key_reused"})
    body = {"delivered": result.delivered, "outcome": result.outcome.value}
    if result.reason is not None:
        body["reason"] = result.reason
    return body


_IDEMPOTENCY_KEY = Header(
    default=None,
    max_length=200,
    description="A key you choose per answer. Resending with the same key and body returns the first result; "
    "the same key with a different body is refused with 409.",
)


@router.post("/sessions/{session_id}/approvals/{request_id}", status_code=202)
async def answer_session_approval(
    session_id: str,
    request_id: str,
    body: ApprovalDecisionBody,
    request: Request,
    principal: SessionRuntimePrincipal = Depends(require_driving_session_principal),
    idempotency_key: str | None = _IDEMPOTENCY_KEY,
) -> dict:
    """Answer one pending approval card raised during an interactive turn.

    `request_id` is the card's OWN opaque id (the native runner's `appr-…` or
    the engine's toolCallId), never the SSE envelope's `id:` line. Auth is the
    same `require_session_principal` every `/api/v1/sessions/{id}/*` route
    uses, and it re-checks the CHAT grant on every call. The first answer to a
    card wins: a later one while the card is still open, from any surface, is
    not sent and reports `outcome: "failed", reason: "already_answered"`. With an
    `Idempotency-Key` header, a resend of the same answer returns the first
    result while this server still remembers the card (not after a restart),
    and the same key with a different answer is a `409
    idempotency_key_reused`. An id the session is NOT holding — already
    resolved, never raised, or a question id sent to this route — reports
    `outcome: "failed", reason: "unknown_request"`, on the native runner and
    the embedded engine alike (`ChatManager._card_is_open`) — see
    `_answer_response`'s docstring for what `failed` does and does not mean.
    That refusal cannot fire for an answer that merely arrives EARLY: the
    runner's gate registers its pending future before emitting the card, and
    the session registers the card before the fan-out that makes it visible
    (Devin review round 3).
    """
    _refuse_companion(principal)
    manager = get_current_chat_manager()
    if manager is None:
        raise HTTPException(status_code=503, detail={"code": "chat_disabled"})
    decision = body.decision
    if decision not in APPROVAL_DECISIONS:
        raise HTTPException(status_code=400, detail={"code": "invalid_decision"})
    from app.auth.critical_actions import ANSWER_CARD_HINT, PERSON_REQUIRED, is_agent_credential, is_person_credential

    try:
        result = await manager.deliver_approval_decision(
            session_id,
            request_id,
            decision,
            sender_email=principal.user["email"],
            by_person=is_person_credential(request, principal.user),
            by_agent=is_agent_credential(request, principal.user),
            idempotency_key=idempotency_key or None,
        )
    except SessionNotFound:
        # Defensive only — neither `deliver_approval_decision` nor
        # `deliver_question_answer` raises this today (a missing runner
        # resolves to `NO_DESTINATION`, not an exception); the real 404 for
        # an unknown session comes from `require_session_principal` above.
        # Kept for the same defensive posture `app/api/chat.py` takes on
        # this call.
        raise HTTPException(status_code=404, detail={"code": "session_not_found"}) from None
    log_safe(
        user_id=principal.user["id"],
        action="agent.session.approval",
        resource=f"session:{session_id}",
        params={"request_id": request_id, "decision": decision, "outcome": result.outcome.value},
    )
    if result.reason == PERSON_REQUIRED:
        raise HTTPException(status_code=403, detail={"code": PERSON_REQUIRED, "message": ANSWER_CARD_HINT})
    return _answer_response(result)


@router.post("/sessions/{session_id}/questions/{request_id}", status_code=202)
async def answer_session_question(
    session_id: str,
    request_id: str,
    body: QuestionAnswerBody,
    principal: SessionRuntimePrincipal = Depends(require_driving_session_principal),
    idempotency_key: str | None = _IDEMPOTENCY_KEY,
) -> dict:
    """Answer (or dismiss) one pending AskUserQuestion card.

    Answers are keyed by the QUESTION TEXT, exactly as the web composer sends
    them (`app/web/static/js/chat.js::renderQuestionRequest`), and a
    multi-select answer is the chosen labels joined with `", "`.

    An `answers` payload that hardens to NOTHING usable (`{}`, whitespace-only
    values, non-string keys/values) is rejected here with `400
    invalid_answer` rather than silently delivered as a dismissal — a caller
    who sent answers asked for those answers to be recorded, and turning that
    into a decline with no signal back is exactly the silent-coercion failure
    mode the no-silent-defaults convention exists to prevent. `dismissed:
    true` remains the only way to actually decline the question.

    Same first-answer-wins and `Idempotency-Key` rules as the approval route,
    and the same unknown-id posture: an engine question id the
    handle no longer holds is reported as `outcome: "failed", reason:
    "unknown_request"`, never `accepted_local` for an answer the engine is
    about to drop (Devin review round 2).
    """
    _refuse_companion(principal)
    manager = get_current_chat_manager()
    if manager is None:
        raise HTTPException(status_code=503, detail={"code": "chat_disabled"})
    wants_dismiss = body.dismissed is True
    has_answers = body.answers is not None
    if wants_dismiss == has_answers:
        raise HTTPException(status_code=400, detail={"code": "invalid_answer"})
    clean_answers = None
    if has_answers:
        clean_answers = ChatManager._harden_question_answers(body.answers)
        if clean_answers is None:
            # The payload survived pydantic (it IS a dict) but nothing in it
            # is a usable str->str pair — `_harden_question_answers` would
            # otherwise coerce this to a dismissal inside the manager, which
            # the caller never asked for. Reject at the edge instead.
            raise HTTPException(status_code=400, detail={"code": "invalid_answer"})
    try:
        result = await manager.deliver_question_answer(
            session_id,
            request_id,
            answers=clean_answers,
            dismissed=wants_dismiss,
            sender_email=principal.user["email"],
            idempotency_key=idempotency_key or None,
        )
    except SessionNotFound:
        # Defensive only — see the matching comment in answer_session_approval.
        raise HTTPException(status_code=404, detail={"code": "session_not_found"}) from None
    log_safe(
        user_id=principal.user["id"],
        action="agent.session.question",
        resource=f"session:{session_id}",
        # The answer TEXT is never audited — an "Other" answer is free text the
        # user typed. `request_id` ties the row to the question if needed.
        params={"request_id": request_id, "dismissed": wants_dismiss, "outcome": result.outcome.value},
    )
    return _answer_response(result)


def _created_by_reader(session: Any, user: dict) -> bool:
    from app.auth.session_sensitivity import real_actor

    email = str(real_actor(user).get("email") or "")
    return bool(email) and str(session.user_email or "").lower() == email.lower()


def _sensitivity_shown(user: dict, session: Any, msgs: list) -> tuple[list, dict[str, Any]]:
    from app.auth.session_sensitivity import sensitivity_on, visible_chat

    if not sensitivity_on() or _created_by_reader(session, user):
        return msgs, {}
    vis, shown = visible_chat(user, session.id, via="agent_session")
    if vis.whole:
        return msgs, {}
    if vis.kind == "none":
        return [], {"content_hidden": True}
    by_id = {message.id: message for message in shown}
    kept = [by_id[message.id] for message in msgs if message.id in by_id]
    return kept, {"content_hidden_after": vis.through_key} if vis.kind == "partial" else {}


@router.get("/sessions/{session_id}")
async def get_session(
    request: Request,
    cursor: str | None = Query(None),
    direction: Literal["forward", "backward"] = Query("forward"),
    limit: int | None = Query(None, ge=1, le=MAX_PAGE_SIZE),
    principal: SessionRuntimePrincipal = Depends(require_session_principal),
) -> dict:
    """The session and its messages. By default the whole history, oldest first,
    as before. ``direction=backward`` returns the newest ``limit`` messages
    instead (oldest first within the page) plus ``next_cursor``, which names
    the page just older and is null at the start of the conversation; pass it
    back as ``cursor``. Backward paging needs a Postgres app-state backend."""
    session = principal.session
    agent_post_seq = int(getattr(session, "thread_agent_post_seq", 0) or 0)
    body: dict[str, Any] = {
        "session_id": session.id,
        "agent_id": session.agent_id,
        "state": "archived" if session.archived else "active",
    }
    if direction == "backward":
        from app.cursor import decode_id_cursor, encode_id_cursor, raise_invalid_cursor
        from src.repositories import agent_conversation_repo

        try:
            before_id = decode_id_cursor(cursor, scope=session.id) if cursor else None
            msgs, more = await asyncio.to_thread(
                agent_conversation_repo().list_messages_before,
                session.id,
                before_id=before_id,
                limit=limit or DEFAULT_PAGE_SIZE,
            )
        except (ValueError, LookupError):
            raise_invalid_cursor()
        body["next_cursor"] = encode_id_cursor(msgs[0].id, scope=session.id) if more and msgs else None
        reaches_newest = before_id is None
    else:
        rows = chat_message_repo().list_messages(session.id, limit=HISTORY_ROW_LIMIT + 1)
        reaches_newest = len(rows) <= HISTORY_ROW_LIMIT
        msgs = rows[:HISTORY_ROW_LIMIT]
    if agent_id_from_request(request) is None:
        msgs, hidden = await asyncio.to_thread(_sensitivity_shown, principal.user, session, list(msgs))
        body.update(hidden)
    if reaches_newest:
        body["agent_post_seq"] = agent_post_seq
    body["messages"] = [
        {
            "id": m.id,
            "role": m.role,
            "content": m.content,
            "tool_calls": m.tool_calls,
            "created_at": m.created_at.isoformat(),
        }
        for m in msgs
    ]
    return body


@router.post("/sessions/{session_id}/cancel", status_code=202)
async def cancel_session(
    session_id: str,
    principal: SessionRuntimePrincipal = Depends(require_session_principal),
) -> dict:
    manager = get_current_chat_manager()
    if manager is None:
        raise HTTPException(status_code=503, detail={"code": "chat_disabled"})
    await manager.cancel(session_id)
    log_safe(
        user_id=principal.user["id"],
        action="agent.session.cancel",
        resource=f"session:{session_id}",
        params={"agent_id": principal.session.agent_id},
    )
    return {}


async def _harvest_before_kill(manager: Any, session_id: str) -> None:
    """Best-effort artifact harvest on `DELETE /api/v1/sessions/{id}`, run
    BEFORE `manager.kill()` tears the sandbox down (the handle is only
    reachable while the session is still live).

    Delegates to `ChatManager.harvest_session_now` — the SAME helper the
    turn-end harvest runs (spec 2026-09-15). That is what makes the two paths
    agree on the three things this route used to get wrong on its own:
    artifacts belong to the SESSION's creator (not the agent's owner, and not
    the deleting actor), an engine-backed handle is read through the engine
    adapter rather than skipped, and the remaining per-session budget is
    respected instead of a fresh per-call cap.

    No-ops (never raises) when the manager has no such helper — a fake or a
    manager shape that predates it — or when the helper itself fails.
    """
    # Stop (and join) the turn-end harvest FIRST: the gate below serializes
    # two harvests against each other, but nothing else stopped a background
    # one from starting after ours returned and reading a sandbox `kill()` was
    # already destroying (Devin review round 6).
    quiesce = getattr(manager, "quiesce_harvests", None)
    if quiesce is not None:
        try:
            await quiesce(session_id)
        except Exception:
            logger.exception("delete_session: quiescing harvests failed for %s", session_id)

    harvest = getattr(manager, "harvest_session_now", None)
    if harvest is None:
        return
    try:
        summary = await harvest(session_id)
        if getattr(summary, "skipped", None) is not None:
            logger.info(
                "delete_session: artifact harvest skipped for %s (%s)",
                session_id,
                summary.skipped,
            )
        else:
            logger.debug("delete_session: artifact harvest completed for %s", session_id)
    except Exception:
        logger.exception("delete_session: artifact harvest failed for %s", session_id)


@router.delete("/sessions/{session_id}", status_code=204)
async def delete_session(
    session_id: str,
    principal: SessionRuntimePrincipal = Depends(require_session_principal),
) -> None:
    refuse_agent_thread(principal.session)
    manager = get_current_chat_manager()
    if manager is not None:
        await _harvest_before_kill(manager, session_id)
        try:
            await manager.kill(session_id, reason="agent_api_delete")
        except Exception:
            logger.exception("kill on agent-session delete failed for %s", session_id)
    chat_session_repo().archive_session(session_id)
    log_safe(
        user_id=principal.user["id"],
        action="agent.session.delete",
        resource=f"session:{session_id}",
        params={"agent_id": principal.session.agent_id},
    )


#: Presigned-GET TTL cap for the opt-in `?redirect=1` download path (C5) —
#: short-lived by design (the tradeoff: a leaked URL is usable for this
#: window without re-authenticating against Agnes at all). The default
#: (non-redirect) download path streams through this authenticated endpoint
#: instead and carries no such exposure.
_ARTIFACT_PRESIGN_TTL_S = 120


#: Default and maximum page size for the artifact listing. `agent_api_artifact_
#: max_files` bounds ONE harvest (20 by default), not a session: an interactive
#: session harvests on every turn, so the row count grows without a ceiling and
#: an unpaged listing grew with it (Devin review, "Artifact listing lacks a
#: total bound"). The spec fixes the envelope (`{data, has_more, next_cursor}`,
#: Decision 10) but not the bound, so this follows the repo's own
#: `command-ux.md` standard for a paged read instead: `limit` + an opaque
#: `cursor`.
_ARTIFACT_PAGE_DEFAULT = 50
_ARTIFACT_PAGE_MAX = 200


def _artifact_cursor_encode(row: dict) -> str:
    """Opaque token for the keyset `(created_at, id)` of `row`."""
    created = row["created_at"]
    stamp = created.isoformat() if hasattr(created, "isoformat") else str(created)
    raw = f"{stamp}\x1f{row['id']}"
    return base64.urlsafe_b64encode(raw.encode("utf-8")).decode("ascii").rstrip("=")


def _same_instant(stored: Any, from_cursor: Any) -> bool:
    """Whether a row's `created_at` and a cursor's are the same instant.

    Both sides are normalized to UTC first: a backend can hand back a naive
    datetime (DuckDB) or an aware one (Postgres) for the very same row, and a
    cursor round-trips through ISO-8601 text, so a bare `==` would reject a
    perfectly good cursor on one backend and accept it on the other.
    """
    if not isinstance(stored, datetime) or not isinstance(from_cursor, datetime):
        return False
    left = stored if stored.tzinfo is not None else stored.replace(tzinfo=UTC)
    right = from_cursor if from_cursor.tzinfo is not None else from_cursor.replace(tzinfo=UTC)
    return left == right


def _artifact_cursor_decode(cursor: str) -> tuple:
    """The `(created_at, id)` key a cursor points at, or `400 invalid_cursor`.

    Opaque on purpose (`command-ux.md`): callers carry it verbatim and never
    construct one, which keeps the pagination key an implementation detail.
    It carries BOTH halves of the key because the repository pages on the key
    itself; the caller additionally checks that the row still exists in this
    session before paging from it (see the route), so a token for a row that
    is gone is refused rather than silently resumed from.
    """
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        stamp, _, artifact_id = base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8").partition("\x1f")
        if not artifact_id:
            raise ValueError("cursor is missing its id half")
        return (datetime.fromisoformat(stamp), artifact_id)
    except (ValueError, UnicodeDecodeError, binascii.Error):
        raise HTTPException(status_code=400, detail={"code": "invalid_cursor"}) from None


@router.get("/sessions/{session_id}/artifacts")
async def list_session_artifacts(
    limit: int = Query(default=_ARTIFACT_PAGE_DEFAULT, ge=1, le=_ARTIFACT_PAGE_MAX),
    cursor: str | None = Query(default=None, description="Opaque token from a prior page's next_cursor."),
    principal: SessionRuntimePrincipal = Depends(require_session_principal),
) -> dict:
    """One page of the artifacts harvested for this session, oldest first.

    The response is the project's standard cursor envelope (`command-ux.md`):
    `{data, has_more, next_cursor}`. `next_cursor` is opaque — carry it back
    verbatim as `cursor` for the next page, never build one. A cursor that cannot
    be decoded, or that names a row this session does not (or no longer) have,
    is `400 invalid_cursor` — never a silent restart from the beginning, and
    never a page from a position that means nothing.

    Paging is over `(created_at, id)` — `created_at` alone ties within a single
    harvest, and an unstable order would skip or repeat rows across pages. The
    keyset and the limit are pushed into the repository query (both backends),
    so the work per request is one page, never the session's whole history.
    """
    repo = agent_artifacts_repo()
    after = None
    if cursor is not None:
        after = _artifact_cursor_decode(cursor)
        # Syntax is not enough (Devin review round 6): a well-formed token for
        # a key this session never issued would silently page from a made-up
        # position. One lookup proves it is a cursor we handed out, for THIS
        # session; anything else is the documented `invalid_cursor` rather
        # than a plausible-looking wrong page.
        row = repo.get(after[1])
        if row is None or row.get("session_id") != principal.session.id:
            raise HTTPException(status_code=400, detail={"code": "invalid_cursor"})
        # BOTH halves, not just the id (Devin review round 7): the timestamp is
        # what the keyset predicate actually pages from, so a token whose id is
        # real but whose stamp was edited would hand back a position the server
        # never issued — repeating or skipping rows rather than being refused.
        if not _same_instant(row.get("created_at"), after[0]):
            raise HTTPException(status_code=400, detail={"code": "invalid_cursor"})
    page, has_more = repo.page_for_session(principal.session.id, limit=limit, after=after)
    return {
        "data": [
            {
                "id": r["id"],
                "filename": r["filename"],
                "size_bytes": r["size_bytes"],
                "content_type": r["content_type"],
                "created_at": r["created_at"].isoformat() if hasattr(r["created_at"], "isoformat") else r["created_at"],
            }
            for r in page
        ],
        "has_more": has_more,
        "next_cursor": _artifact_cursor_encode(page[-1]) if has_more and page else None,
    }


@router.get("/sessions/{session_id}/artifacts/{artifact_id}")
async def download_session_artifact(
    artifact_id: str,
    redirect: bool = Query(
        False,
        description=(
            "Opt-in: 307-redirect to a short-TTL presigned object-store URL instead of "
            "streaming through this authenticated endpoint. Tradeoff: the presigned URL "
            "is usable by anyone who obtains it (e.g. via a proxy log or browser history) "
            "for up to the TTL, with no further Agnes auth check. Default (false) streams "
            "the bytes through this endpoint's own auth instead."
        ),
    ),
    principal: SessionRuntimePrincipal = Depends(require_session_principal),
) -> Response:
    """Download one artifact. `404` for both an unknown id and an id that
    belongs to a different session — same non-leaking posture
    `require_session_principal` already applies at the session level (a
    cross-agent PAT never even resolves a `principal` to get this far)."""
    from app.api.chat_session_files import _ACTIVE_CONTENT_TYPES, _attachment_headers
    from app.chat.artifact_harvest import sanitize_filename

    row = agent_artifacts_repo().get(artifact_id)
    if row is None or row.get("session_id") != principal.session.id:
        raise HTTPException(status_code=404, detail={"code": "artifact_not_found"})

    store = object_store()
    if store is None:
        raise HTTPException(status_code=503, detail={"code": "object_store_unavailable"})

    safe_filename = sanitize_filename(row["filename"] or "")
    content_type = row.get("content_type") or "application/octet-stream"
    if content_type.split(";")[0].strip().lower() in _ACTIVE_CONTENT_TYPES:
        content_type = "application/octet-stream"

    if redirect and hasattr(store, "presign_get"):
        try:
            url = store.presign_get(row["object_key"], ttl_s=_ARTIFACT_PRESIGN_TTL_S)
        except Exception:
            logger.exception(
                "download_session_artifact: presign_get failed for %s — falling back to stream", artifact_id
            )
        else:
            return RedirectResponse(url=url, status_code=307)

    headers = _attachment_headers(safe_filename)

    # Off the event loop AND out of memory (Devin review round 5). The store's
    # reads are blocking network calls, so running them inline stalled every
    # other request for the length of the transfer, and `get_bytes` holds the
    # whole object — up to `agent_api_artifact_max_bytes` (25 MiB default) per
    # concurrent download. `open_stream` is opened in a worker thread (so a
    # missing object is still a clean 404, before any response starts) and
    # then pulled one chunk per hop.
    open_stream = getattr(store, "open_stream", None)
    if callable(open_stream):
        stream = await asyncio.to_thread(open_stream, row["object_key"])
        if stream is None:
            raise HTTPException(status_code=404, detail={"code": "artifact_not_found"})

        async def _chunks() -> AsyncIterator[bytes]:
            try:
                while True:
                    chunk = await asyncio.to_thread(next, stream, None)
                    if not chunk:
                        return
                    yield chunk
            finally:
                # Closing the iterator releases the underlying response —
                # including when the client disconnects mid-download and
                # Starlette throws this generator away.
                with contextlib.suppress(Exception):
                    stream.close()

        return StreamingResponse(_chunks(), media_type=content_type, headers=headers)

    # A store without a streaming read (a test double, an older backend) still
    # gets the read off the loop; only the buffering remains.
    data = await asyncio.to_thread(store.get_bytes, row["object_key"])
    if data is None:
        raise HTTPException(status_code=404, detail={"code": "artifact_not_found"})

    return Response(content=data, media_type=content_type, headers=headers)
