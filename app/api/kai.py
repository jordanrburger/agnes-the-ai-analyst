"""Host-side wiring for an embedded ``kai-agent`` turn engine.

``kai-agent`` is an external Claude-Agent-SDK turn engine that embeds in a host
platform through a ``HostModule`` port — it is not part of this repository, and
nothing here depends on it being present. Its ``jwt`` host adapter expects the
host to supply exactly three things; this module is all three:

- **A session token.** ``POST /api/kai/sessions`` mints the short-lived HS256
  JWT the engine verifies on every call. Its claims *are* the principal the
  engine runs under (``sub`` → user, ``tenant`` → deployment, ``scope_id`` → the
  engine's key for the chat (``runtime_handoff.engine_chat_key``: the session id, or
  its uuid alias for a docker-born ``chat_<hex>`` one) →
  this chat session), plus a ``downstream_credential`` the engine hands back
  to us when it needs per-turn tickets. Agnes owns the chat-session id, so the
  same call creates the ``chat_sessions`` row and returns its id — the caller
  passes it to the engine as ``body.id`` and both sides key off it (no
  cross-database join).
- **A ticket endpoint.** ``POST /api/kai/tickets`` mints one short-lived,
  scope-split broker ticket per egress scope the engine's in-sandbox relay
  needs, once per turn. This is the same ``chat_broker_tickets`` machinery the
  native chat relay uses (``src/repositories/ticket.py``) — the engine's
  ``llm`` scope maps onto a broker scope of the same name and its ``mcp`` scope
  onto ``kai_mcp``. Note the asymmetry: the engine's wire key stays ``mcp``, the
  broker scope it carries does not, and ``_EGRESS_SCOPES`` is the single place
  that mapping lives. Deliberately NOT the native sandbox's ``main``: that scope
  also authenticates ``/api/broker/agnes-api``, so reusing it would hand the
  engine's sandbox the caller's whole non-admin ``/api/*`` replay surface rather
  than LLM egress. ``anthropic_proxy`` accepts both.
- **Brokers.** The LLM one was already built: ``/api/broker/anthropic/{subpath}``
  (``app/api/broker.py``) is a plain pass-through that authenticates a
  ``main``-scoped ticket over ``Authorization: Bearer`` and injects the real
  upstream credential server-side. The engine's relay speaks exactly that
  shape, so no new LLM route is needed — point ``HOST_BROKER_LLM_URL`` at it.
  ``POST /api/kai/mcp`` is the tool equivalent: it forwards the sandbox's
  verbatim Streamable-HTTP request to Agnes's own MCP server under the
  ticket's real identity.

Optionally, a fourth: ``GET /api/kai/workspace`` serves the caller's workspace
tree as one gzipped tarball, which the engine materializes into its sandbox's
project scope. That is what gives the embedded engine Agnes's CLAUDE.md, org
safety hook and bundled skills instead of a bare Claude Code.

The security posture is inherited, not re-invented: the chat sandbox holds no
credential, only a per-turn ticket, and every LLM and MCP byte transits our
broker where it is already authorized, model-gated, budgeted and metered.

Deployment config (all env, like the rest of the broker's upstream wiring):

- ``KAI_HOST_JWT_SECRET`` — HS256 secret shared with the engine's
  ``HOST_JWT_SECRET``. **Unset disables this integration** (every route 503s),
  so an instance that does not embed the engine exposes nothing.
- ``KAI_HOST_JWT_ISSUER`` / ``KAI_HOST_JWT_AUDIENCE`` — must equal the
  engine's ``HOST_JWT_ISSUER`` / ``HOST_JWT_AUDIENCE``; the engine rejects a
  mismatch as an unauthenticated token.
- ``KAI_TENANT_ID`` — the ``tenant`` claim, i.e. the engine's ``projectId``
  tenant key. One value per deployment; every chat row the engine writes is
  scoped by it.
- ``KAI_BROKER_MCP_ENABLED`` — issue the ``kai_mcp`` ticket scope, i.e. let the
  engine's sandbox reach ``/api/kai/mcp``. Unset means the engine registers no
  host MCP server and the agent runs with its built-in tools only.
"""

from __future__ import annotations

import asyncio
import contextlib
import gzip
import hashlib
import hmac
import io
import json
import logging
import os
import tarfile
import threading
import time
import uuid
from base64 import urlsafe_b64encode
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.api.broker import _require_scope, require_broker_ticket
from app.api.kai_channel import build_channel_workspace_archive, handle_channel_mcp, is_channel_seat
from app.auth.access import can_access, require_chat_access
from app.auth.dependencies import _get_db, reject_keboola_header_credential
from app.auth.mcp_oauth import KAI_BROKER_CLIENT_ID, NATIVE_SANDBOX_BROKER_CLIENT_ID
from app.auth.pat_resolver import ADMIN_GATE_CLOSED_CLAIM
from app.chat import channel_turns, sandbox_uploads
from app.chat.artifact_chat import is_artifact_bound
from app.chat.artifact_chat import validate_bound_session as validate_companion_session
from app.chat.artifact_companion import CompanionRefused
from app.chat.memory_rules import RULES_SUBDIR  # the `.claude/rules/` arcname prefix
from app.chat.types import Surface
from app.resource_types import ResourceType
from src.agent_credentials import agent_has_git_credential
from src.audit_helpers import log_safe
from src.repositories import audit_repo, chat_session_repo, ticket_repo
from src.service_accounts import is_system_identity
from src.source_access.session_origin import origin_for_request

if TYPE_CHECKING:
    from app.chat.marketplace_payload import PluginRoots

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/kai", tags=["kai"])

#: Lifetime of a Kai session token *and* of the credential it carries. The
#: engine hard-caps ``exp`` at 24 h and rejects anything longer (there is no
#: revocation on its verify path, so the cap bounds a leaked token's damage
#: window). 12 h keeps a working day inside one token while staying well under
#: that ceiling.
_SESSION_TTL_SECONDS = 12 * 60 * 60

#: Ticket lifetime handed to the engine's relay. Deliberately short: the engine
#: re-mints on every turn, so this only has to outlive a single turn's upstream
#: calls. It must still cover a turn parked on an interactive tool, which is
#: why it is an hour rather than minutes.
_TICKET_TTL_SECONDS = 60 * 60

#: Ticket scope for the credential the engine stores in its session JWT. It is
#: NOT a broker ticket: presenting it to any ``/api/broker/*`` route fails
#: those routes' own ``_require_scope`` check. Its only power is to mint the
#: per-turn tickets below, which is what keeps a long-lived credential out of
#: reach of the sandbox — the sandbox sees per-turn tickets only.
_CREDENTIAL_SCOPE = "kai_session"

#: The engine's egress scopes (core-owned wire names in ``kai-agent``) mapped
#: onto our broker's ticket scopes. ``llm`` is mandatory — the engine rejects a
#: ticket payload without it and fails the turn before any prompt reaches the
#: sandbox.
#: The engine's egress scope names (its ticket-response keys) mapped onto the
#: broker scopes that authenticate them. `llm` maps to the broker's own `llm`
#: scope, NOT to `main`: `main` authenticates `/api/broker/agnes-api` as well
#: as the LLM proxy, so minting the engine's LLM ticket as `main` handed the
#: sandbox the caller's whole non-admin `/api/*` replay surface — reachable
#: even with the tool switch off, which is not what "LLM egress" means.
#:
#: `mcp` needed the identical treatment and at first did not get it, which left
#: the confinement half-done: `/api/broker/agnes-mcp` is gated on the native
#: relay's `mcp` scope and hands off to the same `_replay`, whose own gate
#: "only blocks admin-mutation routes" (`app/api/broker.py`) — so a ticket
#: minted as plain `mcp` opened the very general `/api/*` surface the `llm`
#: split was made to withhold. The engine's tool ticket is therefore minted as
#: `kai_mcp`, a scope only `/api/kai/mcp` accepts. Two consequences beyond the
#: confinement: the engine's ticket can no longer reach `agnes-mcp`, and a
#: NATIVE chat sandbox's `mcp` ticket can no longer reach `/api/kai/mcp` —
#: which is what made that route reachable from sessions it was never designed
#: for in the first place. Both halves found by Devin Review on this PR.
_EGRESS_SCOPES: dict[str, str] = {"llm": "llm", "mcp": "kai_mcp", "otlp": "kai_otlp"}

#: Broker scope of the engine's `git` egress ticket (§D) — minted per session,
#: not per instance, so it is added on top of `_EGRESS_SCOPES` only when the
#: session's agent holds a git credential. Distinct from the native relay's
#: `git` scope for the same reason `kai_mcp` is distinct from `mcp`.
_GIT_BROKER_SCOPE = "kai_git"


def _secret() -> str:
    """The shared HS256 secret, or 503 when this deployment does not embed the
    engine. ``strip()`` guards against a trailing newline from a secret
    manager — an invisible ``\\n`` here is an opaque 401 at the engine."""
    secret = os.environ.get("KAI_HOST_JWT_SECRET", "").strip()
    if not secret:
        raise HTTPException(status_code=503, detail="kai_integration_not_configured")
    return secret


def _issuer() -> str:
    return os.environ.get("KAI_HOST_JWT_ISSUER", "agnes").strip() or "agnes"


def _audience() -> str:
    return os.environ.get("KAI_HOST_JWT_AUDIENCE", "kai-agent").strip() or "kai-agent"


def _tenant_id() -> str:
    return os.environ.get("KAI_TENANT_ID", "agnes").strip() or "agnes"


def _broker_mcp_enabled() -> bool:
    """Whether this instance issues the ``kai_mcp`` ticket scope.

    Routed through :func:`app.instance_config.feature_enabled` rather than a
    bare ``os.environ`` read, because a switch is the one place where "any
    non-blank value is on" is actively harmful: an operator who writes
    ``KAI_BROKER_MCP_ENABLED=false`` to take the engine's tool surface away
    would have handed it to them instead. `feature_enabled` applies the
    shared truthy convention (``0`` / ``false`` / ``no`` / ``off`` / empty are
    off, per ``docs/feature-flags.md``) and lets the same switch be set in
    ``instance.yaml`` under ``kai.broker_mcp_enabled`` for deployments that
    configure Agnes there rather than through the environment.

    Unlike the other ``KAI_*`` names this one is a toggle, not a credential or
    an identity claim — which is why it, alone among them, is registered in
    ``app.switches.SWITCHES``.
    """
    from app.instance_config import feature_enabled

    return feature_enabled("kai", "broker_mcp_enabled", env_var="KAI_BROKER_MCP_ENABLED", default=False)


def _b64url(raw: bytes) -> str:
    """base64url without padding, per RFC 7515 §2."""
    return urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _sign_session_jwt(*, claims: dict[str, Any], secret: str) -> str:
    """Sign ``claims`` as a compact HS256 JWT.

    Hand-rolled rather than pulling a JWT library into this path on purpose:
    ``app/auth/jwt.py`` signs Agnes's *own* session tokens with Agnes's own
    key and claim set, and this token is neither — it is the engine's
    credential, signed with the engine's shared secret, carrying the engine's
    claim vocabulary. Reusing that module would couple two independently
    rotating secrets. HS256 over a JSON pair is ~10 lines and has no
    negotiable parameters (no ``alg`` confusion surface: the algorithm is
    fixed here and fixed at the verifier).

    ``separators`` pins compact JSON so the signed bytes are exactly the bytes
    transmitted.
    """
    segments = [
        _b64url(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode()),
        _b64url(json.dumps(claims, separators=(",", ":"), sort_keys=True).encode()),
    ]
    signing_input = ".".join(segments).encode("ascii")
    signature = hmac.new(secret.encode(), signing_input, hashlib.sha256).digest()
    segments.append(_b64url(signature))
    return ".".join(segments)


class KaiSessionResponse(BaseModel):
    """What a client needs to start talking to the engine: the token to send
    as ``Authorization: Bearer``, and the chat id to send as ``body.id`` so
    the engine's chat row and our ``chat_sessions`` row share a key."""

    chat_id: str
    token: str
    expires_at: int


def _create_session_and_credential(user_email: str, origin: str | None = None) -> tuple[str, str, int]:
    """The synchronous DB half of session minting: the ``chat_sessions`` row
    plus the signed token bound to it (via :func:`mint_engine_session_token`,
    so the route and the embedded provider share one claims definition).
    Split out so the route can offload it off the event loop in one hop.

    The id is a **UUID**, not the repo's default ``chat_<hex>``. The engine
    accepts a client-supplied ``body.id`` — that is what lets both sides key
    off one value with no cross-database join — but it stores it in a Postgres
    ``uuid`` column and validates the shape on the way in, so a ``chat_<hex>``
    id is rejected with ``Invalid UUID`` before the turn starts. Agnes's own
    column is a VARCHAR, so a UUID sits in it unchanged.

    **Known consequence of ``Surface.WEB``:** this is an ordinary chat row, so
    it appears in the caller's chat history — and while the engine holds the
    transcript in its own database, it renders there as an empty, untitled
    conversation. The row itself is deliberate, not incidental: it is the RBAC
    anchor, the GDPR purge target and the join key, so it has to exist. Only
    the *surface value* is a judgement call, and `WEB` is kept because that is
    what these sessions are from the user's side; `list_sessions` filters on
    email + archived and not on surface, so no other value would hide them
    either. Making them presentable is a frontend decision (render from the
    engine, or filter engine-backed rows out of the list) rather than
    something to paper over here.

    **What sharing the row costs, and the half that is still open.** The row
    also shares its `chat_broker_tickets` namespace with a native sandbox on
    the same id. A user opening this conversation in web chat spawns a runner
    whose lifecycle sweep used to delete every ticket for the id — including
    the engine's long-lived credential, killing the session for good with no
    channel to hand it a replacement. That half is closed:
    `SWEEP_EXEMPT_SCOPES` (`src/repositories/ticket.py`) keeps
    `revoke_session` off long-lived credentials, in both backends.

    The converse — an engine turn stripping a live native sandbox's egress
    tickets — was real while both sides minted the same broker scopes, and is
    now closed by construction rather than by policy: a turn touches
    `{llm, kai_mcp, kai_otlp}` (`_EGRESS_SCOPES` values) and a native web-chat sandbox
    holds `{main, mcp, data_apps}` (`app/chat/manager.py`). The sets are
    disjoint with the tool switch on or off, so the engine's *rotation*
    (`revoke_session_scopes`, scope-limited) cannot reach a native ticket.
    Nothing here revokes the literal `mcp` scope; the only `"mcp"` left in this
    module is the engine-facing dict KEY.

    **The other direction is NOT symmetric, and that is deliberate.** An
    earlier version of this note said "neither runtime's rotation can reach the
    other's tickets", which invited the reading that the isolation runs both
    ways. It does not. The native side's `revoke_session` is scope-BLIND — it
    deletes every scope for the id except `SWEEP_EXEMPT_SCOPES` — so opening,
    resuming or killing a native sandbox on a shared id does delete the
    engine's live `llm` / `kai_mcp` tickets, and an engine turn already in
    flight then gets `401 invalid_or_expired_ticket` from the broker until the
    next turn re-mints. One interrupted answer, self-healing.

    An earlier version of this note justified keeping the blind sweep by saying
    it was what stopped a deleted conversation's `llm` ticket from spending the
    instance's LLM budget. That was wrong on the deployment this integration
    targets: the sweep is reached through `ChatManager.kill`, and
    `_kill_quietly` returns early when `app.state.chat_manager is None` — the
    normal state for an instance that embeds the engine without running Agnes's
    own sandbox chat. So on an engine-only instance nothing revoked the ticket,
    and the note was resting on a path that never ran.

    `/api/broker/anthropic` now performs the session-existence check itself for
    `llm`-scoped tickets — the fix this note previously called honest and then
    declined to make. That closes the deletion hole independently of whether a
    chat manager exists, which also means the blind sweep is no longer load
    bearing for it. The sweep is still blind, and the one interrupted turn is
    still the accepted cost; what changed is that the reason is now the cheaper
    failure rather than a security dependency. Both halves found by Devin
    Review on this PR.

    That disjointness is a side effect of confining the tool ticket to
    `kai_mcp`, not an independent guarantee — reusing a native scope here would
    silently restore the collision, which is why `_EGRESS_SCOPES` says so at its
    definition. What remains is narrower than a ticket collision: the row is
    still shared, so it is still an ordinary conversation in the caller's
    history, and a separate id space with its own RBAC anchor and purge target
    is still the cleaner shape. Found by Devin Review; the collision's
    disappearance verified on-branch by ZdenekSrotyr, whose reading was right
    where an earlier version of this note (and my reply defending it) was not.
    """
    # Refuse BEFORE the row insert: with two independent env reads (here and
    # inside the token helper) a secret cleared in between would otherwise
    # leave an orphan untitled session behind a 503.
    _secret()
    session = chat_session_repo().create_session(
        user_email=user_email,
        surface=Surface.WEB,
        session_id=str(uuid.uuid4()),
        origin=origin,
    )
    # The credential is minted against the session (inside the token helper),
    # so resolving it later yields the identity + session without the engine
    # ever sending either.
    token, expires_at = mint_engine_session_token(user_email, session.id)
    return session.id, token, expires_at


#: Both credential-returning routes answer with `no-store`: their bodies are a
#: live session JWT and live broker tickets, and an intermediary or browser
#: cache holding either is a credential at rest in a place nobody audits.
#: `no-store` (not merely `no-cache`) is the directive that forbids writing it
#: down at all. Found by Copilot on this PR.
_NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}


def mint_engine_session_token(user_email: str, session_id: str) -> tuple[str, int]:
    """Sign a fresh engine session JWT for an EXISTING ``chat_sessions`` row.

    The claims contract of ``POST /api/kai/sessions`` minus the row create:
    mints the ``kai_session`` credential the token carries, signs, returns
    ``(token, expires_at)``. The embedded provider
    (``app/chat/kai_engine_provider.py``) authenticates every engine call
    with this — one definition, so its tokens and the route's cannot drift.

    Synchronous (the credential mint is a repo write); event-loop callers go
    through ``asyncio.to_thread``, same as the route does for its DB half.
    Raises the same 503 as every route here when ``KAI_HOST_JWT_SECRET`` is
    unset. Re-minting never revokes an earlier token for the session — each
    is valid to its own ``exp`` (``kai_session`` sits in
    ``SWEEP_EXEMPT_SCOPES``, so lifecycle sweeps do not reap it either).
    """
    secret = _secret()
    credential = ticket_repo().mint(session_id, _CREDENTIAL_SCOPE, ttl_seconds=_SESSION_TTL_SECONDS)
    now = int(time.time())
    expires_at = now + _SESSION_TTL_SECONDS
    from app.chat.runtime_handoff import engine_chat_key

    claims: dict[str, Any] = {
        "sub": user_email,
        "tenant": _tenant_id(),
        "scope_id": engine_chat_key(session_id),
        "downstream_credential": credential,
        # The engine reads this as its `isReadOnly` turn gate; Agnes has
        # no read-only chat mode, so every session is read-write.
        "read_only": False,
        "iss": _issuer(),
        "aud": _audience(),
        "iat": now,
        "exp": expires_at,
    }
    profile_claim = _sandbox_profile_claim(session_id)
    if profile_claim is not None:
        claims["sandbox_profile"] = profile_claim
    token = _sign_session_jwt(claims=claims, secret=secret)
    return token, expires_at


def _sandbox_profile_claim(session_id: str) -> dict[str, Any] | None:
    """The ``sandbox_profile`` claim for the session's agent, or ``None``.

    Agent execution profile, §E/§F of the 2026-09-23 autonomous-coding-agents
    design: ``{template, allow_out, max_turns, tool_timeout_ms,
    turn_budget_usd}`` (unset limits omitted), already clamped to the
    operator's current ``agents.execution`` policy. Omitted entirely — so an
    engine that predates the claim sees the exact token it always did — for
    an agent-less session, an agent without a profile, and (silently) the
    DuckDB app-state backend, where the table cannot exist. A failed profile
    read also omits it (logged): the spend cap the claim carries is enforced
    again, strictly, at the broker on every completion.

    Plus ``git: true`` (§D) when the agent holds a git credential — the one
    case that emits a claim for an agent with no profile (``{"git": true}``).
    """
    from app import agent_execution_policy as exec_policy

    session = chat_session_repo().get_session(session_id)
    agent_id = getattr(session, "agent_id", None) if session is not None else None
    if not agent_id:
        return None
    claim = exec_policy.engine_claim(exec_policy.load_effective_profile(agent_id))
    if is_channel_seat(session):
        return {**(claim or {}), "allow_out": []}
    # Git broker (§D/§F): the engine enables its `insteadOf` rewrite only on
    # `sandbox_profile.git is true`, so the flag rides here under the same
    # condition `/api/kai/tickets` mints the `git` ticket on — and is emitted
    # on its own (`{"git": true}`) for an agent with no execution profile.
    if agent_has_git_credential(agent_id):
        claim = {**(claim or {}), "git": True}
    return claim


def sandbox_profile_fingerprint(session_id: str) -> str:
    """A stable, comparable fingerprint of the session's CURRENT
    ``sandbox_profile`` claim (``""`` when the claim would be omitted).

    Exists so a long-lived caller — ``KaiEngineHandle._bearer`` holds a
    session JWT across many turns — can tell, without re-minting, whether the
    claim it last sent is still the one the engine would get today. An
    operator lowering an ``agents.execution.*_ceiling`` or an owner editing an
    agent's execution profile must reach every OPEN session's next turn, not
    only sessions that happen to mint a fresh token because their JWT is
    expiring; the mint's own margin (``_TOKEN_REFRESH_MARGIN_SECONDS``, 15 of
    a 12 h life) is nowhere near tight enough for that. ``json.dumps(...,
    sort_keys=True)`` rather than the dict itself: two calls must compare
    equal by value, and a dict is not hashable/comparable-by-value the way a
    cache key needs.
    """
    claim = _sandbox_profile_claim(session_id)
    if not claim:
        return ""
    return json.dumps(claim, sort_keys=True, default=str)


@router.post(
    "/sessions",
    response_model=KaiSessionResponse,
    # Same guard every other credential-minting surface carries
    # (`app/api/data_apps.py`, `app/api/cowork_bundle.py`): an
    # `X-StorageApi-Token` header credential must not be exchangeable for a
    # durable follow-on credential. This route mints two — the engine's session
    # JWT and the `kai_session` broker credential behind it, which then mints
    # egress tickets and spends the instance's LLM budget — so it belongs in
    # that set, and `keboola_token_header`'s own description already promises
    # "credential-minting endpoints stay blocked". Route-level so the handler's
    # own `Depends(require_chat_access)` still populates `user` (that gate
    # resolves the caller through `get_current_user`, and FastAPI dedupes the
    # two calls). Found by Devin Review on this PR.
    dependencies=[Depends(reject_keboola_header_credential)],
)
async def create_kai_session(
    response: Response, request: Request, user: dict = Depends(require_chat_access)
) -> KaiSessionResponse:
    """Create a chat session and mint the engine session token for it.

    Authenticated as an ordinary user **who holds the chat grant**: the caller
    can only ever mint a token for **themselves**, because every identity
    claim is taken from the resolved ``user`` and none from the request body.
    There is no request body at all — that is the point. A body-supplied
    ``sub`` would make this an impersonation endpoint.

    ``require_chat_access`` (which resolves the caller through
    ``get_current_user`` and then checks the ``chat`` resource grant) rather
    than bare authentication: this route is the entry point to running an
    agent on this instance, so it carries the same gate the native chat
    routes do. Without it, any authenticated user on an instance that sets
    ``KAI_HOST_JWT_SECRET`` could mint a session credential and spend the
    instance's LLM budget, chat grant or not.

    ``async def`` + ``to_thread`` rather than a plain ``def``: the repo calls
    are synchronous DuckDB/PG work that must not run on the single uvicorn
    event loop (Tier 1, PR #188), and a sync route body would also run inside
    the threadpool where the dev debug-toolbar's profiler cannot stop itself
    ("Failed to stop profiling … same thread" → 500 in local dev). Every other
    route in this family is async for the same reason.
    """
    origin = await asyncio.to_thread(origin_for_request, request, user)
    session_id, token, expires_at = await asyncio.to_thread(_create_session_and_credential, user["email"], origin)
    response.headers.update(_NO_STORE)
    return KaiSessionResponse(chat_id=session_id, token=token, expires_at=expires_at)


def _require_session_credential(request: Request) -> dict[str, Any]:
    """Resolve the session credential the engine presents, or 401.

    Plain ``def`` (not ``async def``) so FastAPI offloads it to the anyio
    thread pool — the body does a synchronous ``ticket_repo().resolve`` DB
    read that must not run on the single uvicorn event loop, matching
    ``app/api/broker.py``'s ``require_broker_ticket``.

    Scope is checked here rather than trusting the caller: a *broker* ticket
    (``main``/``mcp``) presented to this route must not be able to mint more
    tickets, or a sandbox that got hold of one turn's ticket could refresh
    itself indefinitely.
    """
    # The kill switch is checked on EVERY route, not just session creation.
    # Otherwise unsetting it stops new sessions while every already-issued
    # credential keeps minting egress tickets and reaching tools for the rest
    # of its 12 h life — an operator who disables the integration expects it to
    # stop now, and there is no revocation on the engine's own verify path.
    _secret()
    auth = request.headers.get("authorization", "")
    credential = auth[7:] if auth.lower().startswith("bearer ") else ""
    if not credential:
        raise HTTPException(status_code=401, detail="missing_kai_credential")
    row = ticket_repo().resolve(credential)
    if row is None:
        raise HTTPException(status_code=401, detail="invalid_or_expired_kai_credential")
    # The credential's authority is bounded by its session ROW, not only by its
    # own TTL. `SWEEP_EXEMPT_SCOPES` deliberately spares it from the
    # sandbox-lifecycle sweep, and `kill()` — which runs that sweep — is also
    # what a user's permanent delete reaches, so without this check a deleted
    # conversation left the engine able to mint fresh upstream tickets and
    # spend the instance's LLM budget under that user's name for the rest of
    # the credential's 12 h life. Checked here rather than per route so
    # `/tickets` and `/workspace` are both covered by construction.
    session = chat_session_repo().get_session(row["session_id"])
    if session is None:
        raise HTTPException(status_code=401, detail="kai_session_gone")
    if is_channel_seat(session):
        if row.get("scope") != _CREDENTIAL_SCOPE:
            raise HTTPException(status_code=401, detail="kai_credential_scope_mismatch")
        actor, refusal = channel_turns.seat_credential_actor(session.id)
        if actor is None:
            raise HTTPException(status_code=403, detail=refusal or "channel_turn_not_running")
        row["session"] = session
        row["owner"] = None
        row["channel_actor"] = actor
        return row
    # The chat grant is standing authority, not a one-time admission ticket.
    # Gating session creation alone only bounds who may *start*: an admin who
    # then revokes a user's chat access stops native chat at once (the 13 gated
    # routes in `app/api/chat.py`) while this credential keeps minting `llm`
    # tickets and reaching tools for the rest of its 12 h life. Re-checked here,
    # where the session row is read anyway, so `/tickets`, `/mcp` and
    # `/workspace` are covered by construction rather than per route.
    from src.repositories import users_repo

    owner = users_repo().get_by_email(session.user_email)
    if (
        owner is None
        or owner.get("active", True) is False
        or not (is_system_identity(owner) or can_access(str(owner["id"]), ResourceType.CHAT.value, "chat"))
    ):
        raise HTTPException(status_code=403, detail="chat_access_revoked")
    # Carried on the row so `/workspace` renders this caller's prompt without a
    # second read of the session it just proved exists — and, more to the
    # point, so the identity a route acts on is the one the credential was
    # checked against rather than one re-derived later.
    row["session"] = session
    # Same rationale for the owner row: `/workspace` resolves this caller's
    # RBAC-filtered marketplace skills, and it must do so for the identity the
    # chat-access check above just passed — not a second lookup that could
    # answer differently.
    row["owner"] = owner
    if row.get("scope") != _CREDENTIAL_SCOPE:
        try:
            audit_repo().log(
                action="kai_credential_scope_mismatch",
                params={"actual_scope": row.get("scope"), "session_id": row.get("session_id")},
                result="denied",
                client_kind="broker",
            )
        except Exception:
            # Audit logging must never break the deny path itself.
            pass
        raise HTTPException(status_code=401, detail="kai_credential_scope_mismatch")
    return row


def _rotate_egress_tickets(session_id: str, scopes: dict[str, str]) -> dict[str, str]:
    """The synchronous DB half of ticket minting — one offload hop for the
    whole revoke-then-mint sequence.

    One hop keeps the two statements adjacent *within this call*; it does NOT
    serialize concurrent calls, and an earlier version of this docstring
    claimed otherwise. ``asyncio.to_thread`` hands the body to a worker
    thread, so two rotations for the same chat can still interleave as
    revoke(A) → mint(A) → revoke(B) → mint(B), leaving A holding a ticket that
    was retired a moment after it was issued. Not reachable through the engine
    as it stands — its host contract is one rotation per turn per chat, and a
    turn's tickets are minted before the turn starts — so this is a documented
    limit rather than a live bug. If parallel turns per chat ever become
    possible the fix is a per-session lock, or folding revoke+mint into one
    statement that retires only rows older than the new mint; a second offload
    hop would not help. Found by Devin Review on this PR."""
    # Scope-limited on purpose. `revoke_session` would also delete the
    # long-lived session credential the request authenticated with, and the
    # engine has no way to be handed a replacement: its ticket-response schema
    # is `{llm, mcp}` and it keeps using the credential baked into the session
    # JWT. A scope-blind sweep here 401s every subsequent turn.
    # Revoke exactly what this turn re-mints, not every scope the map knows.
    # With the tool switch off `scopes` has no `mcp` key, so sweeping the whole
    # map retired a ticket nothing was going to replace — pointless work, and
    # the reason to align the two. (An earlier version of this comment also
    # claimed the sweep deleted a concurrent web-chat sandbox's MCP ticket.
    # That was true when the engine minted the native `mcp` scope; confining
    # the tool ticket to `kai_mcp` in this same PR made the two sets disjoint,
    # so the collision was already gone by the time this was written — noted by
    # ZdenekSrotyr.) A previously-issued `kai_mcp` ticket is not proactively
    # retired here, which costs nothing: short TTL, and `/api/kai/mcp` refuses
    # outright while the switch is off. Found by Copilot on this PR.
    ticket_repo().revoke_session_scopes(session_id, list(scopes.values()))
    return {
        egress_scope: ticket_repo().mint(session_id, broker_scope, ttl_seconds=_TICKET_TTL_SECONDS)
        for egress_scope, broker_scope in scopes.items()
    }


@router.post("/tickets")
async def issue_kai_tickets(
    response: Response, row: dict[str, Any] = Depends(_require_session_credential)
) -> dict[str, str]:
    """Mint this turn's scope-split broker tickets for the engine's relay.

    Called once per turn by the engine's server (never by the sandbox), which
    pushes the result into the sandbox over stdin. The engine requires ``llm``
    and treats every other key as optional host data, so an instance that
    brokers no MCP upstream simply omits it — here that means
    ``KAI_BROKER_MCP_ENABLED`` unset.

    ``otlp`` is always issued. The engine fails every turn when its ``otlp``
    relay scope is active (``HOST_BROKER_OTLP_URL``) and no ticket arrives,
    while the collector is a runtime setting an admin may clear at any time;
    without one, ``POST /api/broker/otlp/v1/{signal}`` accepts and drops the
    batch, so "export off" never takes chat down.

    Minting retires the session's previous egress tickets, so one live set
    exists per chat and a stale turn's ticket cannot be replayed — mirroring
    the engine's own contract ("minting retires the chat's previous set").
    """
    scopes = dict(_EGRESS_SCOPES)
    if not _broker_mcp_enabled():
        scopes.pop("mcp", None)
    # Git broker (§D): a `git` ticket (broker scope `kai_git`, which only
    # `/api/broker/git/*` accepts) exists only when the session's agent holds a
    # git credential — the same condition that puts `git: true` in the
    # engine's `sandbox_profile` claim, so the engine never enables its
    # `insteadOf` rewrite without a ticket to carry it, or the reverse.
    agent_id = getattr(row.get("session"), "agent_id", None)
    if not is_channel_seat(row.get("session")) and await asyncio.to_thread(agent_has_git_credential, agent_id):
        scopes["git"] = _GIT_BROKER_SCOPE
    response.headers.update(_NO_STORE)
    return await asyncio.to_thread(_rotate_egress_tickets, row["session_id"], scopes)


# ---------------------------------------------------------------------------
# MCP passthrough
#
# The engine's in-sandbox relay speaks plain pass-through: it forwards the
# SDK's verbatim Streamable-HTTP request to whatever URL the host put in the
# `mcp` scope, carrying only that turn's ticket. So this route is a proxy, not
# a replay envelope like `/api/broker/agnes-mcp` — there is no
# `{method, path, body}` to describe, just bytes to forward.
# ---------------------------------------------------------------------------

#: Where the brokered request is dispatched: the mounted Streamable-HTTP MCP
#: app — the same surface, tools and RBAC a Claude Desktop connector reaches;
#: the broker adds no authority of its own.
_MCP_STREAMABLE_PATH = "/api/mcp/http/"


def _mcp_internal_base() -> str:
    """Base URL for the self-call that reaches the mounted MCP app.

    A **real** HTTP hop, not `httpx.ASGITransport`. The transport looks like it
    streams — you can pass `stream=True` — but it runs the whole ASGI app to
    completion, accumulating every `http.response.body` chunk in a list, and
    only then hands back a stream that yields one joined blob. Two consequences
    that both matter here:

    - Nothing reaches the sandbox until the tool has finished. Worse than slow:
      the engine's relay bounds *time to headers* (~15 s), and buffering means
      headers cannot arrive before the tool completes — so every MCP tool
      slower than that bound would die on a relay-level 502 rather than
      returning late.
    - `httpx.Timeout` is inert, because there is no network layer to apply it
      to. A hung tool would hold the request open indefinitely.

    Same env var and default the MCP tools already use for their own self-calls
    (`app/api/mcp_streamable.py`, `app/api/mcp_http.py`), so a deployment that
    has MCP working at all already has this pointing at the right place — and
    if it does not, MCP tools are broken independently of this route.
    """
    return os.environ.get("AGNES_MCP_INTERNAL_URL", "http://localhost:8000").rstrip("/")


#: Bounds on the brokered MCP hop. `read` is generous because a tool may think
#: for a while before writing; `connect` is tight because the target is this
#: same process. Unlike the ASGI transport these are real: the hop is HTTP.
_MCP_PROXY_TIMEOUT = httpx.Timeout(connect=10.0, read=600.0, write=60.0, pool=10.0)

#: TTL of the access token minted for the brokered identity. Short, because it
#: exists only to carry one chat's MCP traffic and is re-minted on demand.
_MCP_ACCESS_TOKEN_TTL_SECONDS = 15 * 60

#: Re-mint this long before expiry so a token cannot lapse mid-request.
_MCP_ACCESS_TOKEN_REFRESH_MARGIN_SECONDS = 60

#: Client id recorded on the minted access token. Not a registered OAuth
#: client — nothing in the verify path requires one — but it labels the rows
#: so an operator reading `oauth_access_tokens` can tell brokered engine
#: traffic from a real connector.
_MCP_CLIENT_ID = KAI_BROKER_CLIENT_ID

#: Scopes the brokered token carries. Must be exactly the MCP app's own
#: vocabulary — `AuthSettings(required_scopes=["read"])` in
#: ``app/api/mcp_streamable.py``, which is also the only scope its client
#: registration issues. Anything else authenticates and then fails the
#: middleware's scope check with `403 insufficient_scope`. This is an OAuth
#: scope, not an authorization decision: RBAC is enforced downstream from the
#: resolved identity, exactly as it is for a real connector.
_MCP_SCOPES = ["read"]

#: session_id -> (token, expires_at, kind). Minting is a DB write, and an MCP
#: turn makes many JSON-RPC calls, so the token is reused across them.
#: In-process like the broker's own budget cache — Agnes runs a single chat
#: worker, and a lost cache just re-mints.
#:
#: `kind` records which identity SHAPE the entry was minted as (`"owner"` — a
#: plain user token; `"agent"` — an agent-session token resolved to a live
#: `AgentPrincipal` per request). The per-call guards recompute the required
#: kind BEFORE the cache is read, and a mismatch is a miss: without that, an
#: owner editing their agent from all-'all' to 'selected' mid-conversation
#: would keep serving the un-narrowed owner token for the rest of the entry's
#: 15-minute life — the same cache-skips-the-guards bug this function already
#: fixed once for the deleted/co-session cases.
#:
#: Swept on every mint (see `_prune_mcp_token_cache`). Without that it is an
#: unbounded leak rather than a cache: a chat's entry is never read again once
#: the chat ends, but it would hold a full JWT for the process lifetime, so
#: memory grew with the number of engine chats ever served and never shrank.
_mcp_token_cache: dict[str, tuple[str, int, str]] = {}

#: Guards every read, prune and write of `_mcp_token_cache`. A `threading.Lock`
#: rather than an asyncio one because the function that touches the cache runs
#: on the anyio worker pool, not the event loop. Held only around the dict
#: operations — never across the DB read or the JWT signing — so mints stay
#: concurrent; two threads racing to mint for one session simply both win, and
#: the last write stands (both tokens are valid and registered).
_mcp_token_cache_lock = threading.Lock()

#: Headers never copied from the sandbox's request. `authorization` is
#: replaced with the minted identity; the rest are hop-by-hop or recomputed by
#: httpx. Mirrors the relay's own drop list.
_MCP_DROP_REQUEST_HEADERS = frozenset(
    {
        "authorization",
        "host",
        "content-length",
        "connection",
        "keep-alive",
        "transfer-encoding",
        "upgrade",
        "te",
        "trailer",
        "proxy-authorization",
        "proxy-connection",
        "accept-encoding",
        "expect",
        "cookie",
        "x-api-key",
        # Forwarding headers, dropped so the sandbox cannot forge the client IP
        # on the internal hop. `trusted_client_ip` (app/auth/client_ip.py) reads
        # `x-forwarded-for` and trusts the RIGHTMOST
        # `AGNES_TRUSTED_PROXY_HOPS` entries; a value the sandbox supplied would
        # arrive as an extra hop, landing an attacker-chosen address in the
        # audit log and in any IP-keyed throttle on this call. The security
        # playbook's rule is to derive the IP from trusted proxy hops only, and
        # forwarding an agent-supplied one defeats the hop arithmetic that rule
        # rests on. Found by Copilot on this PR.
        "x-forwarded-for",
        "x-forwarded-host",
        "x-forwarded-proto",
        "x-forwarded-port",
        "forwarded",
        "x-real-ip",
    }
)

#: Response headers httpx recomputes or that must not cross back into the
#: sandbox. `mcp-session-id` deliberately DOES pass through — the MCP session
#: dies without it.
_MCP_DROP_RESPONSE_HEADERS = frozenset(
    {"content-encoding", "content-length", "transfer-encoding", "connection", "keep-alive", "set-cookie"}
)


def _prune_mcp_token_cache(now: int) -> None:
    """Drop entries whose token has expired.

    An entry is dead weight the moment its token expires — the next mint for
    that session replaces it anyway — and a chat that never comes back would
    otherwise keep a JWT resident for the process lifetime. Sweeping the whole
    dict is fine at this size: one entry per live engine chat, and the sweep
    runs only on a mint (a DB write already dominates it).
    """
    # Snapshot then `pop(..., None)`, and every caller holds
    # `_mcp_token_cache_lock`. `_mint_mcp_access_token` runs under
    # `asyncio.to_thread`, so several worker threads reach this dict at once:
    # iterating it live raised `RuntimeError: dictionary changed size during
    # iteration`, and a bare `del` raced another thread's prune into a
    # `KeyError` — both surfacing as intermittent 500s on `/api/kai/mcp` rather
    # than as anything diagnosable. Found by Copilot on this PR.
    for stale in [sid for sid, entry in list(_mcp_token_cache.items()) if entry[1] <= now]:
        _mcp_token_cache.pop(stale, None)


def _mint_mcp_access_token(session_id: str, *, native_sandbox: bool = False) -> str:
    """An access token the mounted MCP app's verifier accepts, for the
    identity behind ``session_id``.

    The verifier resolves a bearer against ``oauth_access_tokens`` — a plain
    session JWT is not enough — so this mints the same shape the OAuth code
    exchange does and registers it. For a plain solo session that is an Agnes
    session JWT carrying ``scope='mcp-oauth'``, saved with its digest. That
    scope is load-bearing, not decoration: ``resolve_token_to_user`` reads it
    to stamp the stack data-read surface, which is the correct posture for an
    agent surface — the engine follows its user's stack rather than
    inheriting an admin's catalog god-mode.

    **A scope-limited agent session mints the same narrowed identity the
    native replay path does, not the owner.** ``_mint_identity_jwt`` answers
    it with an ``agent_session`` JWT (``mint_agent_session_jwt``) that bakes
    in NO authority: ``resolve_token_to_user`` rebuilds owner-grants ∩
    agent-scope live on every request the MCP tools make under it
    (``AgentPrincipal``), so narrowing the agent or revoking a grant takes
    effect on the very next tool call — a registered bearer is only the
    transport, never the authority. Registering that JWT in
    ``oauth_access_tokens`` is what lets the mounted MCP app's verifier
    accept it; the identity seams downstream are the ones the native broker
    already exercises with the identical token. The same narrowed path is
    taken for an all-'all' agent whose session user is NOT its owner (a
    Slack channel binding: the mentioner), mirroring ``_mint_identity_jwt``'s
    owner-mismatch branch.

    **A co-session is still refused, not resolved to the owner.** Its live
    participant grant-intersection has an equivalent token
    (``mint_co_session_jwt``), but the co-drive surfaces on this provider
    (workspace, copresence seams) have not been built out — refusing keeps
    the documented "conversation without host data access" posture instead
    of shipping tools without the rest.

    On reachability, corrected: this once read "ANY ``mcp``-scoped ticket
    satisfies this route", which was true only while the engine and the native
    relay shared a scope. Confining the tool ticket to ``kai_mcp`` closed that
    path — the native runner mints ``{main, mcp, data_apps}``
    (``app/chat/manager.py``) and none of them reach here. The guards below stay
    because the remaining path is narrower but real: a row created by
    ``/api/kai/sessions`` can BECOME a co-session, or acquire a scope-limited
    agent, while ``/api/kai/tickets`` keeps minting ``kai_mcp`` against it.
    Guards found by Devin Review on the original PR; the stale reachability
    claim likewise.
    """
    import time as _time
    import uuid as _uuid
    from datetime import timedelta

    from app.auth.access import mint_agent_session_jwt
    from app.auth.jwt import create_access_token
    from app.auth.public_url import mcp_issuer_url
    from src.repositories import oauth_clients_repo, users_repo

    now = int(_time.time())

    # Authorization first, cache second. The cache exists to avoid re-signing a
    # JWT, never to skip a check: reading it before the guards below made all
    # three of them unreachable on a hit, so a conversation that was deleted —
    # or that became a co-session, or acquired a scope-limited agent — kept
    # serving tools for the rest of the cache's life. Found by Devin Review on
    # this PR, after those guards had already been added and were bypassed by
    # the very fast path above them. The cost is one session read per call,
    # which this route was already paying elsewhere.
    session = chat_session_repo().get_session(session_id)
    if session is None:
        raise HTTPException(status_code=401, detail="ticket_session_not_found")
    if getattr(session, "is_co_session", False):
        raise HTTPException(status_code=403, detail="mcp_not_available_to_co_session")
    agent = None
    agent_id = getattr(session, "agent_id", None)
    if agent_id:
        from src.repositories import agents_repo

        agent = agents_repo().get_by_id(agent_id)
        if agent is None or agent.get("deleted_at") is not None:
            # Fail CLOSED, exactly as `_mint_identity_jwt` does: a session
            # attributed to a deleted agent must not regain the owner's full
            # authority through the fall-through below.
            raise HTTPException(status_code=401, detail="ticket_agent_not_found")
    user = users_repo().get_by_email(session.user_email)
    if user is None:
        raise HTTPException(status_code=401, detail="ticket_user_not_found")

    # The identity SHAPE this call requires — `_mint_identity_jwt`'s decision,
    # reproduced: any non-passthrough agent (unknown mode values included, per
    # `agent_is_passthrough`'s fail-closed contract) takes the narrowed
    # agent-session path, and so does an all-'all' agent whose session user is
    # not its owner (Slack channel binding: the turn must carry the OWNER-
    # derived AgentPrincipal, not the mentioner's own authority).
    from app.auth.run_identity import KAI_ENGINE, NATIVE_FOUNDATION, run_shape

    shape = run_shape(agent, user["id"], NATIVE_FOUNDATION if native_sandbox else KAI_ENGINE)
    agent_scoped = shape.agent_session
    kind = "agent" if agent_scoped else "owner"
    if native_sandbox:
        kind = f"native-{kind}"

    with _mcp_token_cache_lock:
        cached = _mcp_token_cache.get(session_id)
        if cached and cached[2] == kind and cached[1] - _MCP_ACCESS_TOKEN_REFRESH_MARGIN_SECONDS > now:
            return cached[0]
        _prune_mcp_token_cache(now)

    expires_at = now + _MCP_ACCESS_TOKEN_TTL_SECONDS
    if agent_scoped:
        # No baked-in authority: `resolve_token_to_user` rebuilds the agent's
        # intersection live on every request made under this token, exactly as
        # it does for the native broker's replay identity.
        token = mint_agent_session_jwt(session_id, ttl=_MCP_ACCESS_TOKEN_TTL_SECONDS)
        # Label, not identity — the JWT's own synthetic sub is what resolves.
        subject = f"agent-session:{session_id}"
    else:
        extra_claims = {"scope": "mcp-oauth", "chat_session_id": session_id}
        if shape.admin_gate_closed:
            extra_claims = {"scope": "chat", "chat_session_id": session_id, ADMIN_GATE_CLOSED_CLAIM: True}
        token = create_access_token(
            user_id=user["id"],
            email=user["email"],
            expires_delta=timedelta(seconds=_MCP_ACCESS_TOKEN_TTL_SECONDS),
            token_id=_uuid.uuid4().hex,
            typ="session",
            extra_claims=extra_claims,
        )
        subject = user["id"]
    oauth_clients_repo().save_access_token(
        token=token,
        client_id=NATIVE_SANDBOX_BROKER_CLIENT_ID if native_sandbox else _MCP_CLIENT_ID,
        scopes=list(_MCP_SCOPES),
        expires_at=expires_at,
        subject=subject,
        # Parity with the genuine code exchange, which passes the client's
        # requested `resource` (`app/auth/mcp_oauth.py`). `load_access_token`
        # copies the stored value through without validating, so a `None` is
        # accepted today — but this IS the resource server the token is for,
        # and pinning it now means an SDK that starts enforcing RFC 8707
        # audience binding does not 401 brokered engine traffic while real
        # connectors keep working. Found by Devin Review on this PR.
        resource=mcp_issuer_url(),
    )
    with _mcp_token_cache_lock:
        _mcp_token_cache[session_id] = (token, expires_at, kind)
    return token


def _require_mcp_surface() -> None:
    """503 unless this instance both embeds the engine and brokers its tools.

    A dependency rather than a line in the handler body: FastAPI resolves a
    signature's dependencies in declaration order and `require_broker_ticket`
    is one of them, so a check written in the body ran *after* the ticket had
    already been evaluated — an unconfigured instance answered `401
    missing_broker_ticket` instead of the 503 that means "this integration is
    not here". Declared first, it decides before any credential is inspected.
    Found by Copilot on this PR.
    """
    _secret()
    if not _broker_mcp_enabled():
        raise HTTPException(status_code=503, detail="kai_mcp_not_enabled")


@router.post("/mcp")
async def kai_mcp(
    request: Request,
    _gate: None = Depends(_require_mcp_surface),
    row: dict[str, Any] = Depends(require_broker_ticket),
) -> Response:
    """Forward the engine sandbox's MCP request to Agnes's own MCP server,
    under the ticket's real identity.

    Scope-gated on ``kai_mcp``: neither an ``llm``-scoped ticket nor the native
    sandbox's ``mcp`` can reach the tool surface, mirroring `_require_scope` on
    every other broker route. ``kai_mcp`` and not ``mcp`` because that native
    scope also authenticates ``/api/broker/agnes-mcp``.

    The response streams chunk by chunk. A Streamable-HTTP server answers
    either as JSON or as an SSE stream, and a tool that takes a while to
    produce its result must not be buffered whole — the same mistake the
    Anthropic proxy had to fix for token deltas, and here it additionally
    collides with the engine relay's time-to-headers bound (see
    `_mcp_internal_base` for why this is a real HTTP hop and not an in-process
    ASGI dispatch).
    """
    # Same kill switch as every other route — this one authenticates through
    # the broker ticket dependency, which does not pass through
    # `_require_session_credential`, so it asserts for itself.
    # Availability (kill switch + tool switch) is decided by
    # `_require_mcp_surface`, declared ahead of the ticket dependency.
    _require_scope(row, "kai_mcp")
    seat_session = await asyncio.to_thread(chat_session_repo().get_session, row["session_id"])
    if is_channel_seat(seat_session):
        return await handle_channel_mcp(request, row)
    token = await asyncio.to_thread(_mint_mcp_access_token, row["session_id"])
    return await _forward_mcp_request(request, token)


async def _forward_mcp_request(request: Request, token: str) -> Response:
    body = await request.body()
    headers = {k: v for k, v in request.headers.items() if k.lower() not in _MCP_DROP_REQUEST_HEADERS}
    headers["Authorization"] = f"Bearer {token}"
    # Dropping `content-encoding` from the RESPONSE (`_MCP_DROP_RESPONSE_HEADERS`)
    # is only sound if what we forward is decoded. Two halves, because either
    # alone is a trap: the sandbox's own `accept-encoding` is dropped, but
    # `build_request` re-adds httpx's default `gzip, deflate`, so the upstream
    # may compress even though nothing downstream asked it to — ask for
    # `identity` so a chunk arrives ready to forward and no decoder sits
    # between a slow tool and the agent. And should an upstream compress
    # anyway, `aiter_bytes()` below decodes rather than `aiter_raw()`, which
    # would emit gzip bytes labelled as plain text.
    headers["Accept-Encoding"] = "identity"

    client = httpx.AsyncClient(base_url=_mcp_internal_base(), timeout=_MCP_PROXY_TIMEOUT)
    try:
        upstream_req = client.build_request("POST", _MCP_STREAMABLE_PATH, headers=headers, content=body)
        upstream = await client.send(upstream_req, stream=True)
    # BaseException, not Exception: the client is created outside any
    # `async with`, so this arm is the ONLY thing that closes it before the
    # streaming iterator takes ownership — and the likeliest way to leave here
    # is not an error at all. A sandbox that disconnects, or a shutdown, while
    # we are awaiting `send()` cancels this task, and `asyncio.CancelledError`
    # derives from BaseException, so an `except Exception` arm skipped
    # `aclose()` and leaked the client with its whole connection pool. One
    # socket per cancelled tool call, until the process restarts. Found by
    # Devin Review on this PR.
    except BaseException:
        # Suppressed because we are already unwinding, possibly under
        # cancellation, where the close itself can be interrupted: a failure to
        # clean up must not replace the exception the caller needs to see.
        with contextlib.suppress(Exception):
            await client.aclose()
        raise

    passthrough_headers = {k: v for k, v in upstream.headers.items() if k.lower() not in _MCP_DROP_RESPONSE_HEADERS}

    async def _body_iter():
        try:
            async for chunk in upstream.aiter_bytes():
                yield chunk
        finally:
            # Two closes, each in its own arm, for the same reason the `send()`
            # arm above catches BaseException: once ownership passes to this
            # generator, this `finally` is the ONLY place the client is closed.
            # Run as a plain sequence, a failure of the first `await` skipped
            # the second and stranded the client's whole connection pool — and
            # the likeliest way to get here is the consumer disconnecting, so
            # cleanup runs under cancellation where an `await` in a `finally`
            # can itself be interrupted. The nested `try`/`finally` is what
            # makes the second attempt unconditional; `suppress(Exception)`
            # deliberately does not cover `CancelledError`, which must keep
            # propagating. Found by Devin Review on this PR.
            try:
                with contextlib.suppress(Exception):
                    await upstream.aclose()
            finally:
                with contextlib.suppress(Exception):
                    await client.aclose()

    return StreamingResponse(
        _body_iter(),
        status_code=upstream.status_code,
        headers=passthrough_headers,
        media_type=upstream.headers.get("content-type"),
    )


# ---------------------------------------------------------------------------
# Workspace payload
#
# The engine materializes an opaque gzipped tarball into its sandbox's project
# scope, where the Claude Agent SDK's `project` setting source discovers it —
# so a shipped tree behaves like a local checkout. We ship the same bundled
# workspace template Agnes's own chat sandbox is prepared from, which is what
# makes the embedded engine feel like the native harness rather than a generic
# agent: the platform CLAUDE.md, the org safety hook, and the bundled skills.
# ---------------------------------------------------------------------------

#: Subtrees of the template that describe how to BUILD an Agnes sandbox rather
#: than how to work inside one. They are meaningless in another engine's
#: sandbox — it has its own image — so they are not shipped. Everything else in
#: the template is workspace content and goes as-is.
_WORKSPACE_EXCLUDED_TOPLEVEL = frozenset({"docker-sandbox", "uploads"})

#: Directory names dropped at ANY depth, and the suffix that goes with them.
#: ``__pycache__`` is not workspace content: it is bytecode the SERVER's
#: interpreter compiled when it ran the bundled hook, for a sandbox that never
#: imports the hook as a module. Shipping it costs the engine on every SDK
#: spawn — one more member to upload, list (``tar -tzvf``) and extract — and it
#: breaks this route's byte-stability promise, since the file appears the first
#: time the server happens to execute the hook. ``.git`` is dropped for the
#: same "not workspace content" reason and is checked here rather than
#: separately.
_WORKSPACE_EXCLUDED_DIR_NAMES = frozenset({".git", "__pycache__"})
_WORKSPACE_EXCLUDED_SUFFIX = ".pyc"


def _is_workspace_junk(arcname: str) -> bool:
    """Whether this member is build/cache noise rather than workspace content.

    Applied to the template walk AND to the assembled member set, so a
    marketplace plugin or a previewed skill that carries a ``__pycache__``
    cannot smuggle one in past the walk's own filter.
    """
    parts = arcname.split("/")
    return bool(_WORKSPACE_EXCLUDED_DIR_NAMES.intersection(parts)) or arcname.endswith(_WORKSPACE_EXCLUDED_SUFFIX)


#: Hard ceiling mirroring the engine's own (100 MiB, wire and extracted). The
#: bundled template is ~160 KiB, so this only fires if an operator's override
#: template is enormous — better a clear error here than a failed turn there.
_MAX_WORKSPACE_ARCHIVE_BYTES = 100 * 1024 * 1024

#: Held back from that ceiling when sizing the uploads that may join a
#: payload: tar member headers and padding, and the slack between a file's
#: size when it is measured and when it is read. The engine rejects the whole
#: payload on either bound, and the cost of being wrong is every turn of that
#: chat failing, so the margin is generous rather than tight.
_WORKSPACE_ARCHIVE_HEADROOM_BYTES = 8 * 1024 * 1024


def _workspace_template_root() -> Path:
    """The tree to pack. See :func:`_workspace_source`."""
    return _workspace_source()[0]


def _workspace_source() -> tuple[Path, bool]:
    """``(tree to pack, is the admin's git template override in force)``.

    The tree is an admin-registered Initial Workspace Template when one is
    synced, else the bundled default — the same precedence the analyst-facing
    template flow uses, so the embedded engine's sandbox and an analyst's local
    workspace are prepared from one source of truth rather than drifting apart.

    The flag is returned alongside rather than probed again because it decides
    whether the rendered Workspace Prompt may overwrite ``CLAUDE.md``, and the
    two answers must come from the same snapshot: a de-registration landing
    between two probes would otherwise ship a git template with the DB prompt
    written over it, which is precisely the combination
    ``docs/initial-workspace-override.md`` rules out.
    """
    from app.chat.skills_catalog import BUNDLED_TEMPLATE_DIR
    from src.initial_workspace import _WORKSPACE_SUBDIR, _iwt_snapshot

    try:
        # `_iwt_snapshot()` and not a bare `get_initial_workspace_dir().is_dir()`:
        # the YAML is the source of truth, and an admin can unset the template
        # URL while the clone lingers on disk. Probing the filesystem alone
        # would keep shipping a de-registered template to the engine's sandbox
        # — the exact "unset must beat a stale clone" rule `is_configured()`
        # exists to enforce. The snapshot also collapses the two probes into
        # one, so an unset landing mid-call cannot yield a contradictory answer.
        iwt_root = _iwt_snapshot()
        if iwt_root is not None:
            override = iwt_root / _WORKSPACE_SUBDIR
            if override.is_dir():
                return override, True
    except Exception:
        # A broken/unsynced override must not deny the caller a workspace —
        # fall back to the bundled tree, which is always present.
        logger.warning("kai workspace: override template unreadable, using bundled", exc_info=True)
    return BUNDLED_TEMPLATE_DIR, False


#: Where the rendered Workspace Prompt lands in the shipped tree. Same path
#: `WorkdirManager` writes on a native sandbox (`app/chat/workdir.py`), which
#: is what the Claude Agent SDK reads as the project's instructions.
_WORKSPACE_PROMPT_ARCNAME = "CLAUDE.md"
#: Where an agent's active memories land — kept for a profiled session too.
_AGENT_MEMORY_ARCNAME = f"{RULES_SUBDIR}/agent_memory.md"
_STANDING_INSTRUCTIONS_ARCNAME = f"{RULES_SUBDIR}/standing_instructions.md"


def _editor_prompt_overrides_a_git_template() -> bool:
    """Whether an admin's EDITOR-mode Workspace Prompt is set, i.e. whether it
    replaces a registered git template's own ``CLAUDE.md``.

    This is the condition ``build_zip`` uses, and getting it from there rather
    than from ``run_init`` is the whole point. ``run_init``'s OVERRIDE MODE
    branch does skip the rendered-prompt write, which reads as "a git template
    owns CLAUDE.md, full stop" — and that is how an earlier version of this
    module read it. But the branch obtains its tree from ``build_zip``, which
    has ALREADY overlaid the admin's editor-mode prompt over the clone's
    ``workspace/CLAUDE.md``; its docstring calls that overlay "THE chokepoint"
    for #622, because without it the admin editor would ship nothing in
    override mode. The two mechanisms are not mutually exclusive at all — they
    are layered, and the skip exists only so the same document is not written
    twice.

    So the honest condition is the prompt's own ``source_mode``:

    - ``editor`` with content → the admin's prompt wins, in override mode too,
      and this route must ship it or the engine is the ONE surface running the
      shipped default while every other reads the admin's.
    - ``git`` (or nothing set) → the clone's file ships verbatim, exactly as
      ``build_zip`` leaves it.

    Fails CLOSED to "no overlay": an unreadable prompt must leave the clone's
    own instructions in place rather than blank them. Found by Devin Review on
    this PR, against reasoning of mine that was wrong in both directions before
    it.
    """
    try:
        from src.initial_workspace import resolve_prompt

        content, mode = resolve_prompt("workspace", None)
        return mode == "editor" and content is not None
    except Exception:
        logger.warning("kai workspace: workspace-prompt mode unreadable", exc_info=True)
        return False


def _workspace_prompt_for(session: Any, *, override_active: bool = False, data_overview: bool = False) -> str | None:
    """This session's rendered Workspace Prompt, or ``None`` to ship the
    template's static ``CLAUDE.md`` unchanged.

    The rendered document is RBAC-filtered for the session's USER — it names
    the tables, metrics and skills that identity may reach. A co-session gets
    the un-filtered bundled text instead (the live participant intersection
    cannot be expressed in a static render), expressed as a downgrade rather
    than a refusal because this route's contract is closed (``200`` or
    ``204``) and a ``403`` would fail the turn instead of degrading it.

    An agent session — scope-limited included — DOES get the render, for
    native parity: ``WorkdirManager`` seeds every agent session's workdir
    from the session user's own rendered prompt regardless of agent scope
    (the prompt is advisory text for that same user; enforcement is the live
    ``AgentPrincipal`` intersection at the tool seams, which
    ``_mint_mcp_access_token`` now applies on this provider too). Only a
    deleted agent still falls back — the same fail-closed direction
    ``_mint_identity_jwt`` takes, so a session attributed to a deleted agent
    cannot recover a filtered view under an identity that no longer resolves.
    Note the render is skipped entirely when the agent carries a persona —
    ``_agent_workspace_members`` then replaces ``CLAUDE.md`` outright,
    exactly as ``WorkdirManager._materialize_profile`` does natively.
    """
    if override_active and not _editor_prompt_overrides_a_git_template():
        # Git-bound prompt (or none): the clone's own CLAUDE.md ships verbatim,
        # which is what the native surface does too. See the helper for why
        # "override mode" alone is NOT the right condition.
        return None
    if getattr(session, "is_co_session", False):
        return None
    agent_id = getattr(session, "agent_id", None)
    agent = None
    if agent_id:
        from src.repositories import agents_repo

        agent = agents_repo().get_by_id(agent_id)
        if agent is None or agent.get("deleted_at") is not None:
            return None

    from app.chat.agent_profile import graph_enabled_for
    from app.chat.workspace_prompt import render_sandbox_workspace_prompt

    # The clock is PINNED to the session's start, and that is what keeps this
    # route's byte-stability promise true. The shipped template ends with
    # "generated {{ today }}", so an unpinned render changes at every UTC date
    # rollover — the engine re-fetches on every SDK respawn, so a conversation
    # straddling midnight would rewrite the whole sandbox tree over a date
    # string, which is the same defect class as the gzip container mtime this
    # builder already pins. `started_at` is the right granularity: stable for
    # the life of the conversation the payload belongs to, and it is what the
    # native sandbox's own CLAUDE.md effectively carries, since WorkdirManager
    # renders once at workspace init rather than per turn. Found by Devin
    # Review on this PR.
    # `has_cli=False`: this provider's sandbox image ships no `agnes` binary
    # (the native/docker one stages the wheel at build time, this one is the
    # engine's own image). Without this the rendered prompt tells the agent to
    # open with `agnes catalog`, which exits 127 and costs a whole round trip
    # to recover from — seen in real transcripts on a dev instance. The same
    # surface is reachable here as MCP tools of the same name.
    rendered = render_sandbox_workspace_prompt(
        session.user_email,
        has_cli=False,
        now=getattr(session, "started_at", None),
        data_overview=data_overview,
        graph_enabled=agent is None or graph_enabled_for(agent),
    )
    # Same emptiness guard as `WorkdirManager`: a prompt that renders blank
    # must not blank out the template's own instructions.
    return rendered if rendered and rendered.strip() else None


def _agent_workspace_members(session: Any) -> dict[str, bytes]:
    """The agent-persona overlay for this session's workspace tarball, keyed
    by arcname — empty for a session with no (live) agent.

    The native providers deliver an agent by materializing it into the
    session workdir (``ChatManager._spawn_live`` → ``build_profile`` /
    ``materialize_memories`` → ``WorkdirManager._materialize_profile``),
    which this provider never uploads — the engine reads THIS tarball
    instead. So the same three artifacts are synthesized here, at the same
    paths the native workdir carries them:

    - ``CLAUDE.md`` — the persona + :data:`~app.chat.agent_profile.
      DATA_ACCESS_RAILS`, REPLACING the rendered Workspace Prompt exactly as
      ``_materialize_profile`` replaces it natively (override mode included —
      a persona wins over every CLAUDE.md source on the native path too).
      Only when the agent carries a non-empty ``system_prompt``; the seeded
      default agent (empty prompt) changes nothing, same as natively.
    - ``.claude/skills/agnes-agent-context/SKILL.md`` — the identity skill.
      Minted with ``advertise_memory_write=False``: the engine sandbox has no
      channel to the remember endpoint (no ``agnes-api`` broker scope, no
      ``$AGNES_SERVER`` env), so the curl recipe the native skill carries
      would only ever fail there.
    - the in-budget active memories, rendered by the same helper the native
      seam writes through (``agent_profile.render_memories``), persona or not.

    Deterministic for a given agent row + memory set, preserving the
    archive's byte-stability contract: a persona or memory edit is a
    configuration change and is meant to move the bytes.

    Best-effort like ``_marketplace_components``: the archive's job is to
    carry the workspace, so any failure here degrades to "no agent overlay"
    (the template persona), never to a failed turn. A deleted/missing agent
    contributes nothing — the same fail-closed direction the prompt renderer
    and the MCP mint take.
    """
    agent_id = getattr(session, "agent_id", None)
    if not agent_id:
        return {}
    # Read outside the best-effort block: a session with no surface is a
    # caller bug, not a degraded overlay — the persona's greeting paragraph
    # depends on it (`agent_profile.GREETING_SURFACES`).
    surface = session.surface
    try:
        from app.chat import agent_profile
        from app.chat.toolset_snapshot import snapshot_for_session
        from src.repositories import agents_repo

        agent = agents_repo().get_by_id(agent_id)
        if agent is None or agent.get("deleted_at") is not None:
            return {}

        members: dict[str, bytes] = {}
        profile = agent_profile.build_profile(
            agent,
            surface=surface,
            advertise_memory_write=False,
            user_email=getattr(session, "user_email", None),
            toolset=snapshot_for_session(session, agent),
        )
        if profile is not None:
            members[_WORKSPACE_PROMPT_ARCNAME] = profile.claude_md.encode("utf-8")
            members[f".claude/skills/{profile.skill_name}/SKILL.md"] = profile.skill_body.encode("utf-8")
        memories = agent_profile.render_memories(
            agent,
            agent_profile.memory_reader_ids(session),
            shared_only=agent_profile.memory_audience_is_public(session),
        )
        if memories:
            members[_AGENT_MEMORY_ARCNAME] = memories.encode("utf-8")
        return members
    except Exception:
        logger.warning("kai workspace: agent overlay unavailable, shipping without it", exc_info=True)
        return {}


def _standing_instruction_members(session: Any) -> dict[str, bytes]:
    from src.standing_instructions import resolver

    snapshot = resolver.for_session(session)
    if snapshot is None or snapshot.text is None:
        return {}
    return {_STANDING_INSTRUCTIONS_ARCNAME: snapshot.text.encode("utf-8")}


def _profile_workspace_members(session: Any, owner: dict[str, Any] | None = None) -> dict[str, bytes]:
    """The static chat profile's overlay for this session's tarball — its
    persona (plus the session's own context) as ``CLAUDE.md`` and its skill at
    ``.claude/skills/<skill_name>/SKILL.md`` — or empty for an unprofiled
    session, a co-session, or on any failure.

    The native providers materialize the profile into the session directory
    (``WorkdirManager._materialize_profile``); this provider reads no
    directory, so without this every profile was silently dropped here and a
    Discuss in Agnes session answered "there's no artifact attached to this
    conversation". Resolved from the session row and the shared KV by
    ``app.chat.profile_context.resolve_session_profile`` — the SAME helper the
    manager's spawn uses — never from the gateway's filesystem, which the api
    process serving this route may not share.
    """
    if session is None or getattr(session, "is_co_session", False):
        return {}
    try:
        from app.chat import profile_context

        profile = profile_context.resolve_session_profile(session, owner=owner)
        if profile is None:
            return {}
        return {
            _WORKSPACE_PROMPT_ARCNAME: profile.claude_md.encode("utf-8"),
            f".claude/skills/{profile.skill_name}/SKILL.md": profile.skill_body.encode("utf-8"),
        }
    except CompanionRefused:
        # An `artifact-companion` whose binding no longer holds is REFUSED,
        # never shipped without its overlay: an empty overlay here would
        # hand the engine the reader's default-agent persona and the full
        # workspace — a plain chat wearing the companion's name (B6). The
        # route turns this into a non-200/non-204 the engine treats as fatal.
        raise
    except Exception:
        logger.warning("kai workspace: chat profile unavailable, shipping without it", exc_info=True)
        return {}


def _memory_rule_members(
    session: Any,
    conn: Any = None,
    owner: dict[str, Any] | None = None,
) -> dict[str, bytes]:
    """The corporate-memory rules for this session's tarball, keyed by arcname
    — ``.claude/rules/km_*.md``, the directory Claude Code loads as project
    rules.

    The native providers get these from the session workdir, which
    ``ChatManager`` converges before spawn (``app/chat/workdir.py`` for the
    user's own workspace, ``_narrow_session_memory_rules`` for a session whose
    identity narrows). This provider mounts nothing — the tarball IS its
    project scope — so without this the same admin-granted, *required* item
    would reach a docker sandbox and not this one. That asymmetry is the bug
    class #1552 was, and #2293 is the same bug one directory over: before it,
    the item reached NEITHER chat surface.

    Resolved for the session's EFFECTIVE identity, exactly as the marketplace
    overlay beside it is (``app.chat.session_identity.content_principal``): a
    plain solo session gets its user's own grants, while a scoped agent or a
    co-session resolves through a restricted principal. An agent scoped to one
    memory domain must not begin its turn holding every rule its caller can
    reach — the tool seams would still refuse the wider authority at call
    time, but the rules file IS the delivered content, and text its scope
    exists to withhold has already been handed over by the time anything is
    called. (Devin Review on #2552, against a first version that shipped the
    caller's own set to every session kind.)

    Fail-closed like ``_marketplace_components``: an identity that cannot be
    resolved (deleted agent, unresolvable owner, a co-session with no live
    participants) ships NO memory rules, never the un-narrowed caller's.

    The clock is PINNED to the session's start for the same reason the prompt
    render is: the approved tier is confidence×recency-ranked, and the engine
    re-fetches this archive on every SDK respawn, so an unpinned rank could
    reorder the rollup at a UTC date rollover and churn the whole sandbox tree
    over it.

    ``conn`` is the route's own request-scoped DuckDB connection (``None`` on
    Postgres, where the repository factory resolves instead) — threaded like
    ``_marketplace_components``'s rather than opening a second one mid-request.

    Best-effort like every other overlay here — the renderer never raises, and
    an empty bundle contributes nothing.
    """
    if session is None or getattr(session, "is_co_session", False):
        # A co-drive session links no personal workspace on the native side by
        # design, and "the caller's granted memory" has no single answer for a
        # session several people drive. Kept OUT here too rather than shipping
        # the participant intersection, so the two surfaces agree; they reach
        # the library through the intersection-gated `knowledge_search`.
        return {}
    user_email = getattr(session, "user_email", None)
    if not user_email:
        return {}

    from app.chat.memory_rules import RULES_SUBDIR, render_check_session_rules, render_memory_rule_files
    from app.chat.session_identity import content_principal, narrows_the_caller

    check_files = render_check_session_rules(session)
    if check_files is not None:
        return {f"{RULES_SUBDIR}/{name}": text.encode("utf-8") for name, text in check_files.items()}

    principal = None
    if getattr(session, "agent_id", None):
        if owner is None:
            # No identity to narrow AGAINST. Falling back to the session
            # user's own grants here is the precise shape of the bug this
            # branch exists to prevent, so ship nothing instead.
            return {}
        principal = content_principal(session, owner)
        if not narrows_the_caller(principal, owner):
            principal = None  # a passthrough agent of its own owner
        elif principal is None:
            return {}  # deleted agent / unresolvable owner — fail closed

    files = render_memory_rule_files(
        user_email,
        principal=principal,
        conn=conn,
        now=getattr(session, "started_at", None),
    )
    if files:
        from app.chat.memory_rules import record_session_decision_delivery, record_session_memory_delivery
        from src.memory_rules import DECISIONS_FILENAME

        record_session_memory_delivery(session, owner=owner)
        record_session_decision_delivery(session, principal or owner, owner, rendered=files.get(DECISIONS_FILENAME))
    return {f"{RULES_SUBDIR}/{name}": text.encode("utf-8") for name, text in (files or {}).items()}


def _data_overview_arcname() -> str:
    from app.chat.data_overview import DATA_OVERVIEW_FILENAME

    return f"{RULES_SUBDIR}/{DATA_OVERVIEW_FILENAME}"


def _data_overview_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("chat_data_overview"))


def _overview_user(user_email: str, conn: Any) -> dict[str, Any] | None:
    from app.chat.workspace_prompt import resolve_prompt_user

    return resolve_prompt_user(user_email, conn)


def _gather_overview_inputs(user: dict[str, Any], conn: Any, *, as_of: Any) -> Any:
    from app.chat.data_overview_source import gather_overview_inputs

    return gather_overview_inputs(user, conn, as_of=as_of)


def _semantic_rows_for(user: dict[str, Any], conn: Any) -> list[dict[str, Any]]:
    from app.api.semantic_models import _accessible_valid_rows

    return _accessible_valid_rows(user, conn)


def _render_semantic_cache(rows: list[dict[str, Any]], *, generated_at: str) -> dict[str, str]:
    from src.semantic.cache_render import render_semantic_cache

    return render_semantic_cache(rows, generated_at=generated_at)


_SEMANTIC_ARC_PREFIX = "semantic/"


def _semantic_members(user: dict[str, Any], conn: Any, started_at: Any) -> dict[str, bytes]:
    stamp = started_at.strftime("%Y-%m-%dT%H:%M:%SZ")
    out: dict[str, bytes] = {}
    for relpath, text in _render_semantic_cache(_semantic_rows_for(user, conn), generated_at=stamp).items():
        if relpath.startswith("/") or any(part in ("", ".", "..") for part in relpath.split("/")):
            logger.warning("kai workspace: dropped a semantic cache path that escapes its directory")
            continue
        out[f"{_SEMANTIC_ARC_PREFIX}{relpath}"] = text.encode("utf-8")
    return out


def _data_overview_members(
    session: Any,
    conn: Any = None,
    owner: dict[str, Any] | None = None,
) -> dict[str, bytes]:
    if not _data_overview_enabled():
        return {}
    if session is None or getattr(session, "is_co_session", False):
        return {}
    user_email = getattr(session, "user_email", None)
    started_at = getattr(session, "started_at", None)
    if not user_email or started_at is None:
        return {}
    if getattr(session, "agent_id", None):
        if owner is None:
            return {}
        from app.chat.session_identity import content_principal, narrows_the_caller

        principal = content_principal(session, owner)
        if principal is None or narrows_the_caller(principal, owner):
            return {}
    try:
        user = _overview_user(user_email, conn)
        if user is None:
            return {}
        inputs = _gather_overview_inputs(user, conn, as_of=started_at)
        if inputs is None:
            return {}
    except Exception:
        logger.exception("kai workspace: data overview failed")
        return {}
    try:
        semantic = _semantic_members(user, conn, started_at)
    except Exception:
        logger.exception("kai workspace: semantic cache files failed")
        semantic = {}
    packed = {name.split("/", 2)[1] for name in semantic}
    try:
        import dataclasses

        from app.chat.data_overview import render_data_overview

        text = render_data_overview(
            dataclasses.replace(inputs, models=tuple(m for m in inputs.models if m.slug in packed))
        )
    except Exception:
        logger.exception("kai workspace: data overview failed")
        return {}
    if not text:
        return {}
    return {_data_overview_arcname(): text.encode("utf-8"), **semantic}


def _paths_without_replaced_semantic(paths: dict[str, Path], members: dict[str, bytes]) -> dict[str, Path]:
    replaced = {name.split("/", 2)[1] for name in members if name.startswith(_SEMANTIC_ARC_PREFIX)}
    return {
        name: path
        for name, path in paths.items()
        if not (name.startswith(_SEMANTIC_ARC_PREFIX) and name.split("/", 2)[1] in replaced)
    }


def _user_memory_arcname() -> str:
    from app.chat.user_memory_rules import USER_MEMORY_FILENAME

    return f"{RULES_SUBDIR}/{USER_MEMORY_FILENAME}"


def _chat_user_memory_available() -> bool:
    from app.chat.user_memory import chat_user_memory_available

    return chat_user_memory_available()


def _agent_row(agent_id: str) -> dict[str, Any] | None:
    from src.repositories import agents_repo

    return agents_repo().get_by_id(agent_id)


def _as_utc(moment: datetime) -> datetime:
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def _active_notes_in_budget(agent: dict[str, Any], session: Any) -> list[dict[str, Any]]:
    from app.chat.agent_profile import _MEMORY_BUDGET_CHARS, memory_reader_ids, select_in_budget
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import memory_notes_repo
    from src.sharepoint_access.manifest import readable_agent_memories, reader_scopes

    owner = str(agent.get("owner_user_id") or "")
    readers = memory_reader_ids(session)
    if not agent.get("is_default") or readers != [owner]:
        return []
    notes = memory_notes_repo().list_active(reader=MemoryReader.notebook_of_user(owner))
    notes = readable_agent_memories(reader_scopes(readers), notes)
    as_of = getattr(session, "started_at", None)
    if as_of is not None:
        cutoff = _as_utc(as_of)
        notes = [note for note in notes if note.get("activated_at") is None or _as_utc(note["activated_at"]) <= cutoff]
    in_budget, _shadowed = select_in_budget(notes, _MEMORY_BUDGET_CHARS)
    return in_budget


def _user_memory_agent(session: Any, owner: dict[str, Any] | None) -> dict[str, Any] | None:
    from app.chat.user_memory import session_agent_in_scope

    if not _chat_user_memory_available():
        return None
    agent_id = getattr(session, "agent_id", None)
    if session is None or not agent_id:
        return None
    try:
        agent = _agent_row(agent_id)
    except Exception:
        logger.exception("kai workspace: user memory agent lookup failed")
        return None
    if not session_agent_in_scope(session, agent, owner.get("id") if owner else None):
        return None
    return agent


def _user_memory_members(session: Any, agent: dict[str, Any]) -> dict[str, bytes]:
    from app.chat.user_memory import memory_on_for

    if not memory_on_for(session, agent):
        return {}
    from app.chat.user_memory import write_mode_of
    from app.services.memory_auto_default_notify import notify_memory_auto_default

    notify_memory_auto_default(agent)
    try:
        from app.chat.user_memory_rules import render_user_memory_rules

        text = render_user_memory_rules(
            _active_notes_in_budget(agent, session),
            write_mode=write_mode_of(agent),
        )
    except Exception:
        logger.exception("kai workspace: user memory rule file failed")
        return {}
    return {_user_memory_arcname(): text.encode("utf-8")}


def _uploads_dir_for(session: Any) -> Path | None:
    """Where this session's chat uploads live, or ``None`` for a session that
    has none. They are packed at ``uploads/<name>``, the path the composer's
    own message names.

    The native providers get these from the session workdir: ``uploads`` is in
    ``WORKSPACE_LINK_ENTRIES``, so it is symlinked at the live workspace
    directory and a file pasted mid-session is simply there. This provider
    mounts nothing — the tarball IS its project scope — so without this the
    upload surface 1.0.0 shipped as a headline reached a docker sandbox and
    not this one, and the failure was invisible until the answer arrived: the
    upload succeeded, the toast said ``uploads/<name>``, and the model
    correctly reported that no such path existed (#2589). Same bug class as
    #2567 one directory over, and the one member of that family the user
    creates by hand.

    Spawn-scoped, like the whole archive — the engine fetches it once per SDK
    process spawn — so this is what a sandbox is BUILT with. A file that
    appears afterwards rides the turn instead
    (``app/chat/sandbox_uploads.py``); the two channels are complementary and
    that module holds the reasoning. What goes in here is recorded for the
    turn path to read (once the pack has succeeded — see
    ``_build_workspace_archive``), which is what keeps the two from re-sending
    each other's work or contradicting each other about what the sandbox
    holds.

    Skipped for a co-session, matching ``_memory_rule_members`` beside it and
    the native side it mirrors: ``prepare_ephemeral_session_dir`` links no
    workspace entries at all, so a co-drive sandbox has never had the owner's
    uploads and must not start now.

    Budgeted (``MAX_ARCHIVE_UPLOAD_BYTES``) and newest-first: a per-file cap
    of 20 MiB times a workspace's accumulated uploads would otherwise walk
    into the engine's 100 MiB ceiling and turn a slow first token into a
    failed turn.
    """
    if session is None or getattr(session, "is_co_session", False):
        return None
    user_email = getattr(session, "user_email", None)
    if not user_email:
        return None
    from app.chat.workdir import user_uploads_dir

    return user_uploads_dir(user_email)


_SESSION_OUTPUTS_MAX_FILES = 2000


def _session_outputs_members(session: Any, *, budget_bytes: int) -> dict[str, Path]:
    if session is None:
        return {}
    from app.chat import runtime_handoff
    from app.chat.runtime_workspace import workspace_dir
    from app.chat.workdir import WORKSPACE_LINK_ENTRIES

    if not runtime_handoff.runtime_state(session.id) or not runtime_handoff.engine_seed_pending(session.id):
        return {}
    root = workspace_dir(session)
    if root.is_symlink() or not root.is_dir():
        raise HTTPException(status_code=409, detail="runtime_workspace_missing")
    excluded = set(WORKSPACE_LINK_ENTRIES) | {".claude", ".agnes", "CLAUDE.md", "CLAUDE.local.md"}
    excluded.discard("outputs")
    members = {}
    remaining = budget_bytes
    for directory, dirs, names in os.walk(root, followlinks=False):
        parent = Path(directory)
        dirs[:] = [name for name in dirs if not (parent == root and name in excluded)]
        if any((parent / name).is_symlink() for name in dirs):
            raise HTTPException(status_code=409, detail="runtime_workspace_unsupported_link")
        for name in sorted(dirs):
            if len(members) >= _SESSION_OUTPUTS_MAX_FILES:
                raise HTTPException(status_code=409, detail="runtime_workspace_too_large")
            path = parent / name
            members[path.relative_to(root).as_posix()] = path
        for name in sorted(names):
            path = parent / name
            if parent == root and name in excluded:
                continue
            if path.is_symlink() or not path.is_file():
                raise HTTPException(status_code=409, detail="runtime_workspace_unsupported_entry")
            relative = path.relative_to(root).as_posix()
            size = path.stat().st_size
            if len(members) >= _SESSION_OUTPUTS_MAX_FILES or size > remaining:
                raise HTTPException(status_code=409, detail="runtime_workspace_too_large")
            remaining -= size
            members[relative] = path
    return members


def _build_channel_handoff_archive(session: Any, conn: Any = None) -> bytes:
    members = _runtime_history_member(session, conn)
    if not members:
        return build_channel_workspace_archive(session)
    from app.chat.channel_turns import channel_claude_md

    members["CLAUDE.md"] = channel_claude_md(session).encode("utf-8")
    budget = _MAX_WORKSPACE_ARCHIVE_BYTES - _WORKSPACE_ARCHIVE_HEADROOM_BYTES - sum(map(len, members.values()))
    if budget < 0:
        raise HTTPException(status_code=409, detail="runtime_workspace_too_large")
    files = _session_outputs_members(session, budget_bytes=budget)
    members.update({name: b"" if path.is_dir() else path.read_bytes() for name, path in files.items()})
    buffer = io.BytesIO()
    with gzip.GzipFile(fileobj=buffer, mode="wb", mtime=0) as gz, tarfile.open(fileobj=gz, mode="w|") as tar:
        for name, data in sorted(members.items()):
            info = tarfile.TarInfo(name=name)
            info.size = len(data)
            info.mode = files[name].stat().st_mode & 0o777 if name in files else 0o644
            if name in files and files[name].is_dir():
                info.type = tarfile.DIRTYPE
            tar.addfile(info, io.BytesIO(data))
    archive = buffer.getvalue()
    if len(archive) > _MAX_WORKSPACE_ARCHIVE_BYTES:
        raise HTTPException(status_code=409, detail="runtime_workspace_too_large")
    return archive


def _runtime_history_member(session: Any, conn: Any = None) -> dict[str, bytes]:
    from types import SimpleNamespace

    from app.chat import runtime_handoff
    from src.repositories import chat_message_repo, chat_session_participants_repo

    if session is None or not runtime_handoff.engine_seed_pending(session.id):
        return {}
    repo = SimpleNamespace(
        list_messages=chat_message_repo().list_messages,
        get_session_participants=chat_session_participants_repo().get_session_participants,
    )
    return {".agnes/history.md": runtime_handoff.history_archive(repo, session).encode("utf-8")}


def _visible_upload_names_for(session: Any) -> dict[str, Path]:
    """This session's chat-scoped subset of ``_uploads_dir_for`` (TEAG-212).

    Same co-session / missing-email short-circuit as :func:`_uploads_dir_for`
    (an empty mapping either way, so the archive carries no uploads for a session
    that has none by design) — the chat id is what narrows the shared
    directory down to what THIS chat may see.
    """
    if session is None or getattr(session, "is_co_session", False):
        return {}
    user_email = getattr(session, "user_email", None)
    chat_id = getattr(session, "id", None)
    if not user_email or not chat_id:
        return {}
    from app.chat.sandbox_uploads import visible_upload_paths

    return visible_upload_paths(user_email, chat_id)


#: Project-scope settings file inside the shipped tree — where a plugin's hooks
#: have to end up, since this shape has no installed plugin to carry them.
_SETTINGS_ARCNAME = ".claude/settings.json"

#: Project-scope MCP config inside the shipped tree.
_MCP_ARCNAME = ".mcp.json"

_TURN_REQUEST_HOOK_SOURCE = Path(__file__).resolve().parents[1] / "chat" / "turn_request_hook.py"
_TURN_REQUEST_HOOK_ARCNAME = ".claude/hooks/agnes_turn_request.py"
_ENGINE_RAIL_ENV = {"CLAUDE_CODE_DISABLE_BACKGROUND_TASKS": "1"}


def _engine_rail_hooks() -> dict[str, list[dict[str, Any]]]:
    command = {"type": "command", "command": f'python3 "$CLAUDE_PROJECT_DIR/{_TURN_REQUEST_HOOK_ARCNAME}"'}
    return {
        "UserPromptSubmit": [{"hooks": [command]}],
        "SessionStart": [{"matcher": "compact", "hooks": [command]}],
    }


def _marketplace_identity(session: Any, owner: dict[str, Any] | None) -> Any:
    """The identity the marketplace overlay is resolved FOR — see
    :func:`app.chat.session_identity.content_principal`, which is the whole of
    it and is shared with the corporate-memory overlay below (#2293) so two
    kinds of delivered TEXT cannot disagree about who a session is.

    Fail-closed like its caller: ``None`` means ``_marketplace_components``
    ships no marketplace content, never the un-narrowed caller's.
    """
    from app.chat.session_identity import content_principal

    return content_principal(session, owner)


def _marketplace_components(
    conn: Any, owner: dict[str, Any] | None
) -> tuple[dict[str, Path], dict[str, Any], dict[str, Any]]:
    """``(files, hooks, mcp_servers)`` from the caller's stack, or all empty.

    This is the kai-agent half of ``chat.bootstrap_marketplace``, and it is
    deliberately a different SHAPE from the sibling providers'. They get the
    marketplace as a directory and let the sandbox's own CLI install real
    plugins (``app/chat/marketplace_payload.export_marketplace_tree`` +
    ``app/chat/runner.py::_register_workspace_marketplace``). That is impossible
    here: a plugin install writes state into the CLI's HOME registry, and Agnes
    never enters this provider's sandbox — this tarball IS its project scope.

    So the plugins are flattened into project-scope files instead:
    ``.claude/skills/``, ``.claude/agents/``, ``.claude/commands/``, plus merged
    ``hooks`` and ``mcpServers`` blocks. Every component type still reaches the
    agent; what is lost is the plugin namespace, which is why
    ``app.chat.skills_catalog`` reports bare invocation tokens for this delivery
    mode and namespaced ones for the other.

    Best-effort by design: the archive's job is to carry the workspace, and a
    marketplace that fails to resolve must degrade to "no marketplace content",
    never to a failed turn (the engine treats any non-200/204 as fatal).
    """
    empty: tuple[dict[str, Path], dict[str, Any], dict[str, Any]] = ({}, {}, {})
    if owner is None:
        return empty
    try:
        from app.chat.config import load_chat_config
        from app.chat.marketplace_payload import materialize_plugin_components
        from app.chat.skills_catalog import DELIVERY_NONE, marketplace_delivery
        from app.secrets import _state_dir

        # Gated on delivery being enabled AT ALL, not on the provider being
        # `kai-agent`: this route exists to serve the engine, so if it is being
        # called the engine is in play, and the flattened shape is the only one
        # it can receive. Reading the provider here would ALSO refuse the
        # content on an instance whose `chat.provider` still says `docker` while
        # the engine is configured — a distinction the caller has already
        # settled by fetching this.
        #
        # The overlay file is the same one `app/main.py` boots the chat runtime
        # from — not `switch_value()`, which would answer from the static base
        # config the running chat config never reads (see `Switch.runtime_view`).
        if marketplace_delivery(load_chat_config(_state_dir() / "instance.yaml")) == DELIVERY_NONE:
            return empty
        return materialize_plugin_components(conn, owner)
    except Exception:
        logger.warning("kai workspace: marketplace unavailable, shipping template only", exc_info=True)
        return empty


def _marketplace_plugin_roots(conn: Any, owner: dict[str, Any] | None) -> PluginRoots | None:
    if owner is None:
        return None
    try:
        from app.chat.config import load_chat_config
        from app.chat.marketplace_payload import materialize_plugin_roots
        from app.chat.skills_catalog import DELIVERY_NONE, marketplace_delivery
        from app.secrets import _state_dir

        if marketplace_delivery(load_chat_config(_state_dir() / "instance.yaml")) == DELIVERY_NONE:
            return None
        return materialize_plugin_roots(conn, owner)
    except Exception:
        logger.warning("kai workspace: plugin roots unavailable, shipping flattened components only", exc_info=True)
        return None


def _plugin_root_members(
    plugin_roots: PluginRoots,
    overlay: dict[str, Path],
    paths: dict[str, Path],
    synthesized: dict[str, bytes],
) -> dict[str, bytes]:
    rendered = {
        arcname: payload
        for arcname, payload in plugin_roots.rendered.items()
        if arcname in overlay and paths.get(arcname) == overlay[arcname]
    }
    return {
        arcname: payload
        for arcname, payload in {**plugin_roots.members, **rendered}.items()
        if arcname not in synthesized and not _is_workspace_junk(arcname)
    }


def _workspace_member_bytes(paths: dict[str, Path], synthesized: dict[str, bytes]) -> int:
    total = sum(len(payload) for payload in synthesized.values())
    for arcname, path in paths.items():
        if arcname in synthesized or _is_workspace_junk(arcname):
            continue
        try:
            total += path.stat().st_size
        except OSError:
            continue
    return total


def _merged_json_member(template_bytes: bytes | None, key: str, additions: dict[str, Any]) -> bytes | None:
    """The template's JSON file with ``additions`` merged under ``key``.

    Returns ``None`` when there is nothing to add, so the caller ships the
    template's own file untouched. A template file that is not a JSON object is
    left alone too — overwriting an operator's settings with a synthesized one
    would be a worse failure than not delivering hooks.
    """
    if not additions:
        return None
    base: dict[str, Any] = {}
    if template_bytes:
        try:
            parsed = json.loads(template_bytes.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            logger.warning("kai workspace: %s is not valid JSON; not merging %s", key, key)
            return None
        if not isinstance(parsed, dict):
            return None
        base = parsed
    block = base.get(key)
    merged = dict(block) if isinstance(block, dict) else {}
    for name, value in additions.items():
        existing = merged.get(name)
        if isinstance(existing, list) and isinstance(value, list):
            merged[name] = [*existing, *value]
        else:
            merged[name] = value
    base[key] = merged
    return (json.dumps(base, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _with_approved_mcp_servers(settings_bytes: bytes | None, names: list[str]) -> bytes | None:
    """Add ``names`` to the settings' ``enabledMcpjsonServers`` allow-list.

    Returns ``None`` when there is nothing to do or the file cannot be parsed —
    the caller then ships the template's own settings rather than replacing them
    with a synthesized guess.
    """
    base: dict[str, Any] = {}
    if settings_bytes:
        try:
            parsed = json.loads(settings_bytes.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return None
        if not isinstance(parsed, dict):
            return None
        base = parsed
    existing = base.get("enabledMcpjsonServers")
    allow = list(existing) if isinstance(existing, list) else []
    for name in names:
        if name not in allow:
            allow.append(name)
    base["enabledMcpjsonServers"] = allow
    return (json.dumps(base, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _preview_skill_dir(session: Any) -> Path | None:
    """The one draft-skill directory in this session's workspace, if any.

    A preview session has exactly one (``WorkdirManager.materialize_preview_
    skill`` writes it), and it is the only thing under the session's own
    ``.claude/skills`` that is not also in the shared workspace. Returning the
    directory rather than the file keeps a multi-file skill (``references/``)
    intact.

    Everything here is defensive: this runs inside the archive builder, whose
    contract is 200-or-204, so a missing directory is a None and never a
    raise.
    """
    sid = getattr(session, "id", None)
    email = getattr(session, "user_email", None)
    if not sid or not email:
        return None
    # Same derivation WorkdirManager uses — imported rather than reimplemented,
    # so a change to the on-disk layout cannot leave these two disagreeing.
    from app.chat.workdir import session_dir_for

    try:
        root = session_dir_for(email, str(sid))
    except ValueError:
        return None
    skills = root / ".claude" / "skills"
    if not skills.is_dir():
        return None
    marker = skills / ".preview"
    if not marker.is_file():
        return None
    name = marker.read_text(encoding="utf-8").strip()
    if not name:
        return None
    candidate = skills / name
    # Containment again at the read side: the name came off disk, but this
    # path is built from it and the check costs nothing.
    resolved = candidate.resolve()
    if skills.resolve() not in resolved.parents:
        return None
    return candidate if candidate.is_dir() else None


def _build_workspace_archive_once(
    session: Any = None,
    *,
    conn: Any = None,
    owner: dict[str, Any] | None = None,
) -> tuple[bytes | None, int]:
    """Pack this caller's workspace into the gzipped tar the engine expects,
    or ``None`` when there is nothing to ship.

    The rendered Workspace Prompt REPLACES the template's static ``CLAUDE.md``
    (and is added when the template ships none), exactly as ``WorkdirManager``
    overwrites that file on a native sandbox. Without it the embedded engine
    ran on the shipped default instructions while every other surface honoured
    the admin's configured ones — the template TREE is the same on both sides,
    but the instructions are per-user and rendered, so packing the tree alone
    is not enough. Found by Devin Review on this PR.

    A session bound to an agent additionally gets the agent overlay
    (:func:`_agent_workspace_members`): the persona ``CLAUDE.md`` (which then
    wins over the rendered prompt, override mode included — native parity
    with ``_materialize_profile``), the identity skill, and the agent's
    active memories.

    Every solo session also gets the caller's corporate memory as
    ``.claude/rules/km_*.md`` (:func:`_memory_rule_members`) — the same files
    ``agnes pull`` writes on a laptop and ``WorkdirManager`` now converges into
    a native sandbox's workspace, so an item marked *required* is required on
    every surface (#2293).

    ...except in override mode, where the git template's ``CLAUDE.md`` is
    authoritative verbatim and the admin Workspace Prompt is mutually exclusive
    with it by design (``run_init``'s OVERRIDE MODE branch in
    ``app/chat/workdir.py``, and ``docs/initial-workspace-override.md``).
    Overwriting there would make the engine the only surface that merges two
    override mechanisms the platform deliberately keeps apart.

    Every solo session also gets the caller's chat uploads as
    ``uploads/<name>`` (:func:`_upload_members`) — the directory the docker
    provider symlinks into its session dir, and the path the composer's own
    message names when a file is attached.

    The caller's RBAC-filtered marketplace skills are overlaid into
    ``.claude/skills/<name>/`` on top of the template
    (:func:`_marketplace_skill_members`) — which is how a stack skill becomes
    invokable on this provider at all: it spawns no runner, so the in-sandbox
    ``claude plugin install`` the sibling providers rely on never happens here.
    A marketplace skill SHADOWS a bundled one of the same name, matching
    ``merged_skills``'s "marketplace wins name clashes" rule; the shadowed
    directory is dropped wholesale rather than merged, so no file of the loser
    survives inside the winner.

    Members are relative POSIX paths of regular files only — the engine
    rejects the whole payload on an absolute path, a `..` segment, or any
    non-file member (symlink, device), so those are filtered here rather than
    failing someone's turn. Directories are implicit.
    """
    started = time.monotonic()
    # An artifact-bound session (an `artifact-companion`, or a bound
    # `artifact-discuss` conversation — `is_artifact_bound`) is validated
    # BEFORE the missing-root early
    # return below (B6): "no workspace" (204 → the engine's bare defaults)
    # is a plain chat, which a companion may never become. Refused when the
    # binding no longer holds, refused when there is no tree to carry its
    # persona; both reach the engine as a fatal status, never as silence.
    companion = is_artifact_bound(session)
    if companion:
        validate_companion_session(session, owner)
    root, override_active = _workspace_source()
    if not root.is_dir():
        if companion:
            raise CompanionRefused("companion_workspace_unavailable", 409)
        return None, 0

    # The agent overlay first: a persona REPLACES the rendered Workspace
    # Prompt (native parity — `_materialize_profile` writes the profile's
    # CLAUDE.md over whatever the workspace carries, override mode included),
    # so the render is skipped outright rather than computed and discarded.
    agent_members = {} if session is None else _agent_workspace_members(session)
    if session is not None:
        from app.chat.turn_record import record_delivery

        record_delivery(session)
    # A static chat profile (Discuss in Agnes, the agent/data-package
    # builders, the Studio authors) outranks both: it REPLACES the agent's
    # persona and identity skill — memories stay, as they do natively — and
    # the Workspace Prompt, exactly as `ChatManager._spawn_live` decides on
    # the native providers. Resolved through the one helper both paths share.
    profile_members = _profile_workspace_members(session, owner)
    if companion and not profile_members:
        # Fail closed: `_profile_workspace_members` degrades every OTHER
        # failure to an empty overlay (a plain chat keeps its default agent's
        # persona, which is fine there); for a companion that would ship the
        # reader's default agent's persona and the full workspace under the
        # companion's name. Any reason the overlay is missing is a refusal.
        raise CompanionRefused("companion_persona_unavailable", 409)
    if profile_members:
        # ...except for a companion, which keeps NOTHING of the agent
        # overlay (B1): not the memories either. The session's agent is the
        # reader's default agent — editable, possibly populated — and the
        # pinned agent contributes instructions only, through the profile.
        agent_members = {} if companion else {k: v for k, v in agent_members.items() if k == _AGENT_MEMORY_ARCNAME}
        agent_members.update(profile_members)
    overview_members = {} if profile_members else _data_overview_members(session, conn, owner)
    memory_agent = None if profile_members else _user_memory_agent(session, owner)
    if memory_agent is not None:
        agent_members.pop(_AGENT_MEMORY_ARCNAME, None)
    claude_md = None
    if session is not None and _WORKSPACE_PROMPT_ARCNAME not in agent_members:
        claude_md = _workspace_prompt_for(
            session, override_active=override_active, data_overview=bool(overview_members)
        )

    paths: dict[str, Path] = {}
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.is_symlink():
            continue
        rel = path.relative_to(root)
        if rel.parts[0] in _WORKSPACE_EXCLUDED_TOPLEVEL or _is_workspace_junk(rel.as_posix()):
            continue
        paths[rel.as_posix()] = path

    # Resolved for the session's effective identity: a narrowing agent gets
    # the intersection-filtered set, not its caller's whole stack.
    marketplace_identity = _marketplace_identity(session, owner)
    overlay, hooks, mcp_servers = _marketplace_components(conn, marketplace_identity)
    plugin_roots = _marketplace_plugin_roots(conn, marketplace_identity)
    if profile_members:
        # A profiled session drops the workspace's BUNDLED skills — they are
        # written for a chat user and out-shout the persona — exactly as
        # `WorkdirManager._materialize_profile` skips only the workspace's
        # top-level `.claude/skills` natively. The caller's marketplace skills
        # (`overlay`) stay, as `.claude/agnes-marketplace` does natively: a
        # Discuss session needs artifact-publisher to comment or publish.
        # Settings, hooks, MCP servers and rules are configuration and stay.
        paths = {k: v for k, v in paths.items() if not k.startswith(".claude/skills/")}
    if overlay:
        # Shadow whole SKILL directories, not individual files: a bundled skill
        # the marketplace overrides must contribute nothing to the winner (a
        # leftover `references/stale.md` would still be read by the agent).
        # Agents and commands are single files by convention, so a plain
        # overwrite is already wholesale for them.
        shadowed = {"/".join(arcname.split("/")[:3]) for arcname in overlay if arcname.startswith(".claude/skills/")}
        paths = {k: v for k, v in paths.items() if not any(k.startswith(f"{root}/") for root in shadowed)}
        paths.update(overlay)

    # A draft SKILL being previewed by the /skills builder. The native
    # providers get it because WorkdirManager wrote it into the session
    # directory they mount; this provider mounts nothing — the tarball IS its
    # project scope — so without this the preview would silently do nothing
    # here while working on docker. That asymmetry is exactly the bug #1552
    # was: a skill the menu advertises and the sandbox has never heard of.
    #
    # Read from the session directory rather than from the manager's memory,
    # so both delivery paths carry the same bytes from the same source. Best
    # effort, like everything else in this archive: a preview that fails to
    # pack must degrade to a chat without the skill, never to a failed turn.
    try:
        preview_root = _preview_skill_dir(session)
        if preview_root is not None:
            for path in preview_root.rglob("*"):
                if path.is_file():
                    rel = path.relative_to(preview_root.parent.parent.parent)
                    paths[rel.as_posix()] = path
    except Exception:
        logger.exception("kai workspace: preview skill overlay failed")

    # Synthesized members: the agent overlay (persona CLAUDE.md, identity
    # skill, memories), the rendered prompt, plus the two config files a
    # flattened plugin needs (its hooks and MCP servers have no installed plugin
    # to live in). Config files merge into the template's own rather than
    # replacing it, so an operator's settings survive; a synthesized arcname
    # wins over a same-named tree/overlay file at pack time.
    synthesized: dict[str, bytes] = dict(agent_members)
    # Corporate memory: distinct arcnames from every other overlay (the
    # `km_*.md` namespace is server-managed and nothing else writes it), so
    # order against the agent overlay does not matter. The template's own
    # `km_*.md`, if an operator's override repo vendors any, is dropped rather
    # than shipped alongside: the native surface prunes that namespace on every
    # convergence, and "server-managed" has to mean the same thing here.
    paths = {k: v for k, v in paths.items() if not k.startswith(f"{RULES_SUBDIR}/km_")}
    paths.pop(_AGENT_MEMORY_ARCNAME, None)
    paths.pop(_STANDING_INSTRUCTIONS_ARCNAME, None)
    synthesized.update(_memory_rule_members(session, conn, owner))
    if not companion and not profile_members:
        synthesized.update(_standing_instruction_members(session))
    paths.pop(_data_overview_arcname(), None)
    paths = _paths_without_replaced_semantic(paths, overview_members)
    synthesized.update(overview_members)
    if _chat_user_memory_available():
        paths.pop(_user_memory_arcname(), None)
    if memory_agent is not None:
        synthesized.update(_user_memory_members(session, memory_agent))
    if session is not None and _WORKSPACE_PROMPT_ARCNAME not in agent_members:
        # Whatever the CLAUDE.md is — the render, or the template's own file
        # shipped verbatim in override mode — it must ask for the ```sources
        # block the chat renders, or every answer with a figure reads
        # "Sources — none declared". Native parity: `WorkdirManager.run_init`.
        from app.chat.agent_profile import ensure_provenance_rails

        if claude_md is None and (template_md := paths.get(_WORKSPACE_PROMPT_ARCNAME)) is not None:
            try:
                claude_md = template_md.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                logger.warning("kai workspace: template CLAUDE.md unreadable", exc_info=True)
        # `is not None`: a zero-byte template file still gets the contract,
        # as it does natively.
        if claude_md is not None:
            claude_md = ensure_provenance_rails(claude_md)
    if claude_md:
        synthesized[_WORKSPACE_PROMPT_ARCNAME] = claude_md.encode("utf-8")
    settings_additions: dict[str, Any] = dict(hooks)
    for event, groups in _engine_rail_hooks().items():
        existing = settings_additions.get(event)
        settings_additions[event] = [*(existing if isinstance(existing, list) else []), *groups]
    synthesized[_TURN_REQUEST_HOOK_ARCNAME] = _TURN_REQUEST_HOOK_SOURCE.read_bytes()
    executable_members: frozenset[str] = frozenset()
    if plugin_roots is not None and plugin_roots.members:
        from app.chat.marketplace_payload import plugin_path_hooks

        root_members = _plugin_root_members(plugin_roots, overlay, paths, synthesized)
        if _chat_user_memory_available():
            root_members.pop(_user_memory_arcname(), None)
        budget = _MAX_WORKSPACE_ARCHIVE_BYTES - _WORKSPACE_ARCHIVE_HEADROOM_BYTES
        if _workspace_member_bytes(paths, {**synthesized, **root_members}) > budget:
            logger.warning("kai workspace: plugin roots do not fit the archive, shipping flattened components only")
        else:
            synthesized.update(root_members)
            executable_members = plugin_roots.executables
            for event, groups in plugin_path_hooks(plugin_roots.executable_dirs).items():
                existing = settings_additions.get(event)
                settings_additions[event] = [*(existing if isinstance(existing, list) else []), *groups]
    for arcname, key, additions in (
        (_MCP_ARCNAME, "mcpServers", mcp_servers),
        (_SETTINGS_ARCNAME, "hooks", settings_additions),
    ):
        template_file = paths.get(arcname)
        merged = _merged_json_member(template_file.read_bytes() if template_file is not None else None, key, additions)
        if merged is not None:
            synthesized[arcname] = merged
    if (settings_with_hooks := synthesized.get(_SETTINGS_ARCNAME)) is not None:
        with_env = _merged_json_member(settings_with_hooks, "env", _ENGINE_RAIL_ENV)
        if with_env is not None:
            synthesized[_SETTINGS_ARCNAME] = with_env
    if mcp_servers:
        # A project `.mcp.json` server is untrusted-by-default: the CLI parks it
        # at "Pending approval (run `claude` to approve)" until a human says yes,
        # which no one can do in a headless sandbox — so the server would be
        # delivered and never usable. Pre-approve exactly the ones Agnes put
        # there. This is not a widening of trust: on the sibling providers the
        # same servers arrive inside an installed plugin and register with no
        # prompt at all, and both sets come from the caller's admin-granted,
        # RBAC-filtered stack.
        template_file = paths.get(_SETTINGS_ARCNAME)
        base_bytes = synthesized.get(_SETTINGS_ARCNAME) or (
            template_file.read_bytes() if template_file is not None else None
        )
        approved = _with_approved_mcp_servers(base_bytes, sorted(mcp_servers))
        if approved is not None:
            synthesized[_SETTINGS_ARCNAME] = approved

    # The caller's own uploads go LAST, and against whatever extracted-size
    # allowance the rest of the tree leaves. The engine applies its 100 MiB
    # ceiling to the summed member sizes BEFORE extraction as well as to the
    # wire bytes, so a compressible tree can slip past a compressed-only check
    # and then have the whole payload rejected — which fails every turn, not
    # just the uploads. Uploads are the only member set a user grows without
    # bound, so they are the ones that yield; a base tree that alone exceeds
    # the ceiling is an operator problem and is raised as one, here, rather
    # than as an opaque engine-side failure per turn.
    base_bytes = _workspace_member_bytes(paths, synthesized)
    if base_bytes > _MAX_WORKSPACE_ARCHIVE_BYTES:
        raise HTTPException(status_code=500, detail="kai_workspace_too_large")
    upload_entries = sandbox_uploads.selected_archive_uploads(
        _uploads_dir_for(session),
        budget_bytes=min(
            sandbox_uploads.MAX_ARCHIVE_UPLOAD_BYTES,
            _MAX_WORKSPACE_ARCHIVE_BYTES - _WORKSPACE_ARCHIVE_HEADROOM_BYTES - base_bytes,
        ),
        visible_names=_visible_upload_names_for(session),
    )
    # They are the user's file at the path the user's own message names, so
    # they win any collision with a template or marketplace member spelled
    # `uploads/...`.
    paths.update({sandbox_uploads.archive_arcname(e): e.path for e in upload_entries})
    synthesized.update(_runtime_history_member(session, conn))
    used = _workspace_member_bytes(paths, synthesized)
    if used > _MAX_WORKSPACE_ARCHIVE_BYTES - _WORKSPACE_ARCHIVE_HEADROOM_BYTES:
        raise HTTPException(status_code=409, detail="runtime_workspace_too_large")
    runtime_files = _session_outputs_members(
        session, budget_bytes=_MAX_WORKSPACE_ARCHIVE_BYTES - _WORKSPACE_ARCHIVE_HEADROOM_BYTES - used
    )
    paths.update(runtime_files)

    names = sorted(n for n in {*paths, *synthesized} if n in runtime_files or not _is_workspace_junk(n))

    buffer = io.BytesIO()
    members = 0
    # Byte-stability needs BOTH timestamps pinned, not just the members': the
    # engine re-fetches on every SDK respawn, and a payload that differs only
    # by timestamp would churn the sandbox tree for no reason.
    #
    # `tarfile.open(mode="w:gz")` builds its own GzipFile with no mtime, so the
    # gzip *container* header carries `time.time()` even when every member
    # carries `mtime=0` — two packs of an identical tree a second apart then
    # differ in 4 header bytes. So the gzip layer is constructed explicitly
    # with `mtime=0` and the tar written into it uncompressed (`w|`).
    with gzip.GzipFile(fileobj=buffer, mode="wb", mtime=0) as gz, tarfile.open(fileobj=gz, mode="w|") as tar:
        for arcname in names:
            if arcname in synthesized:
                # Synthesized rather than read: the rendered prompt and the
                # merged config files have no file on disk, and building the
                # header here keeps them under the same pinning as every
                # other member.
                payload = synthesized[arcname]
                info = tarfile.TarInfo(name=arcname)
                info.size = len(payload)
                info.mode = 0o755 if arcname in executable_members else 0o644
                body: Any = io.BytesIO(payload)
            else:
                path = paths[arcname]
                info = tar.gettarinfo(str(path), arcname=arcname)
                body = io.BytesIO() if info.isdir() else path.open("rb")
            info.mtime = 0
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            try:
                tar.addfile(info, body)
            finally:
                body.close()
            members += 1

    if members == 0:
        return None, 0
    archive = buffer.getvalue()
    if len(archive) > _MAX_WORKSPACE_ARCHIVE_BYTES:
        raise HTTPException(status_code=500, detail="kai_workspace_too_large")
    # Tell the turn path what this payload carries, now that it demonstrably
    # does. It cannot work that out for itself — the engine alone decides
    # whether a turn materializes a payload or reconnects to a process that
    # already read one, and a pre-warm can do it before Agnes holds a handle
    # for the chat at all — so without this record a turn either re-sends a
    # file the sandbox was built with or calls one undeliverable that the
    # payload carried. AFTER the pack, and re-verified there, so a file
    # replaced mid-pack is left out of the record rather than recorded under
    # bytes the tarball did not take.
    sandbox_uploads.record_archive_uploads(str(getattr(session, "id", "") or ""), upload_entries)
    # The engine re-fetches this on every SDK process spawn, and everything
    # downstream of the fetch scales with what is in here: the upload into the
    # sandbox, the `tar` listing it is validated against, the extraction and
    # the publish copy (`materializeWorkspacePayload` in the engine). So the
    # three numbers that explain a slow first token — how long the build took,
    # how many members the engine must list, how many bytes it must move — are
    # logged per fetch rather than left to be guessed at from a stopwatch.
    logger.info(
        "kai workspace archive built: session=%s members=%d bytes=%d in %d ms",
        str(getattr(session, "id", "") or "")[:12],
        members,
        len(archive),
        int((time.monotonic() - started) * 1000),
    )
    return archive, members


def _verify_workspace_archive(archive: bytes, *, expected_members: int) -> None:
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(archive), mode="rb") as gz:
            with tarfile.open(fileobj=gz, mode="r|") as tar:
                found = sum(1 for _ in tar)
            while gz.read(1 << 20):
                pass
    except (OSError, EOFError, tarfile.TarError) as exc:
        raise ValueError(f"unreadable archive: {exc}") from exc
    if found != expected_members:
        raise ValueError(f"members {found} != expected {expected_members}")


def _build_workspace_archive(
    session: Any = None,
    *,
    conn: Any = None,
    owner: dict[str, Any] | None = None,
) -> bytes | None:
    last: Exception | None = None
    for attempt in (1, 2):
        packed = False
        try:
            archive, members = _build_workspace_archive_once(session, conn=conn, owner=owner)
            if archive is None:
                return None
            packed = True
            _verify_workspace_archive(archive, expected_members=members)
        except (OSError, tarfile.TarError, ValueError) as exc:
            last = exc
            logger.warning("kai workspace archive attempt %d failed: %s", attempt, exc)
            if packed:
                sandbox_uploads.clear_archive_uploads(str(getattr(session, "id", "") or ""))
            continue
        logger.info(
            "kai workspace archive verified: session=%s attempt=%d bytes=%d sha256=%s",
            str(getattr(session, "id", "") or "")[:12],
            attempt,
            len(archive),
            hashlib.sha256(archive).hexdigest()[:16],
        )
        return archive
    logger.error("kai workspace archive invalid after retry: %s", last)
    raise HTTPException(status_code=500, detail="kai_workspace_invalid")


@router.get(
    "/workspace",
    # Without this FastAPI also advertises `application/json` on the 200, from
    # its default response class — so the spec offered a media type this route
    # never returns.
    response_class=Response,
    # The generated schema described this 200 as `application/json` — the return
    # annotation is all FastAPI has to go on, and the body is a tarball. Stated
    # explicitly so a client generated from the spec expects bytes. Found by
    # Copilot on this PR.
    responses={
        200: {
            "content": {"application/gzip": {"schema": {"type": "string", "format": "binary"}}},
            "description": "gzipped tar archive of the caller's workspace tree",
        },
        204: {"description": "this deployment ships no workspace payload"},
    },
)
async def kai_workspace(
    row: dict[str, Any] = Depends(_require_session_credential),
    conn: Any = Depends(_get_db),
) -> Response:
    """Serve this caller's workspace tree as one gzipped tarball.

    Closed contract: exactly ``200`` with the archive, or ``204`` for "this
    caller has no workspace". Any other status fails the engine's turn, so
    there is no partial answer — an unreadable template falls back to the
    bundled tree rather than erroring.

    Authenticated by the session credential, not a broker ticket: the engine's
    *server* fetches this once per SDK process spawn, and the sandbox never
    sees it.

    The payload is per-session, because the ``CLAUDE.md`` inside it is the
    RBAC-filtered Workspace Prompt and the ``.claude/skills`` overlay is the
    caller's RBAC-filtered marketplace set. It stays byte-stable for a given
    session and configuration — the session, not merely the caller, because the
    rendered document carries a date and is therefore pinned to
    ``started_at``. That stability is what the engine's re-fetch on every SDK
    respawn relies on; a stack change (a plugin subscribed or dropped) is a
    configuration change and is meant to move the bytes. So is an upload: the
    caller's ``uploads/`` rides this payload, and a file they attached is
    content they expect the next sandbox to hold, not churn. Stability is
    per-STATE, not per-session-forever — two packs of the same workspace are
    byte-identical however far apart, which is all the re-fetch needs.
    """

    # One hop off the event loop for the whole payload: rendering the prompt is
    # a synchronous DB read and packing is filesystem work.
    if is_channel_seat(row["session"]):
        seat_archive = await asyncio.to_thread(_build_channel_handoff_archive, row["session"], conn)
        return Response(content=seat_archive, media_type="application/gzip")
    try:
        archive = await asyncio.to_thread(_build_workspace_archive, row["session"], conn=conn, owner=row.get("owner"))
    except CompanionRefused as refused:
        # Deliberately outside the closed 200/204 contract: the engine treats
        # any other status as fatal for the turn, which is the only correct
        # outcome for a companion whose binding no longer holds (B6). Audited
        # like every other companion refusal — reason and stage, no content.
        log_safe(
            user_id=(row.get("owner") or {}).get("id") or row["session"].user_email,
            action="chat.companion_denied",
            resource=f"session:{row['session'].id}",
            params={"reason": refused.reason, "stage": "workspace"},
        )
        raise refused.http() from refused
    if archive is None:
        return Response(status_code=204)
    return Response(content=archive, media_type="application/gzip")
