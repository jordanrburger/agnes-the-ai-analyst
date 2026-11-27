"""Chat sandbox secret broker routes (2026-07-14 incident hardening).

The in-sandbox loopback relay (``app/chat/relay.py``) never holds a real
credential — it forwards CLI/MCP traffic to these routes carrying only an
opaque, short-lived ticket (``src/repositories/ticket.py``). These routes:

- ``POST /api/broker/anthropic`` — inject the real ``ANTHROPIC_API_KEY``
  server-side and forward to the pinned Anthropic API. The agent-supplied
  request never carries (or can redirect) the real key or host.
- ``POST /api/broker/agnes-api`` / ``POST /api/broker/agnes-mcp`` — resolve
  the ticket to the caller's real Agnes identity, mint an ordinary session
  JWT for that identity, and replay the described ``{method, path, body}``
  request in-process through the *same* FastAPI app instance that received
  the broker call (``request.app``) via ``httpx.ASGITransport``. This keeps
  every access-control check (RBAC, admin gates, resource grants) exactly as
  live as a direct call — the broker adds no privilege of its own.
"""

from __future__ import annotations

import asyncio
import base64
import collections
import json
import logging
import os
import random
import re
import time
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timezone
from time import monotonic_ns
from typing import Any, Dict, Optional
from urllib.parse import unquote, urlsplit

import httpcore
import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.requests import ClientDisconnect

from app.api import broker_count_tokens_cache
from app.api.broker_agent_policy import (
    BUDGET_STOP_CAPPED,
    cached_month_total,
    cached_prefix_tokens,
    check_budget,
    check_model,
    check_model_value,
    check_run_budget,
    mark_budget_refused,
    parse_usage,
    parse_usage_from_edges,
    record_budget_stop,
    record_cache_prefix,
    run_budget_state,
    usage_accumulator,
)
from app.api.broker_answer_cap import MESSAGES_WIRE, AnswerUnaffordable, CappedBody, cap_body, count_payload
from app.api.broker_vertex import (
    COUNT_TOKENS_MODEL,
    count_tokens_to_vertex,
    has_thinking_binding_control,
    messages_to_vertex,
    parse_vertex_path,
    sanitize_beta_header,
    strip_unsupported_thinking_fields,
    validate_vertex_target,
    vertex_upstream_base,
)
from app.auth.access import mint_agent_session_jwt
from app.auth.admin_routes import dependant_calls as _dependant_calls
from app.auth.admin_routes import route_requires_admin as _route_requires_admin
from app.auth.admin_routes import route_requires_session_token as _route_requires_session_token
from app.auth.data_app_viewer import is_data_app_collaborator
from app.auth.jwt import create_access_token
from app.auth.pat_resolver import ADMIN_GATE_CLOSED_CLAIM
from app.chat.turn_context import TurnRecord, read_turn, started_no_later_than
from app.chat.turn_usage import add_turn_timing, add_turn_usage
from src.net import ssrf_safe_client
from src.observability import content_policy as _content_policy
from src.observability import otel as _otel
from src.observability.llm_context import LlmCallContext
from src.observability.llm_error_reason import classify_error_reason
from src.observability.llm_record import LlmCallRecord, build_record
from src.observability.otlp_scrub import OtlpBatchUndecodable, empty_export_response, scrub_logs, scrub_traces
from src.agent_action_policy import is_action_mode_session
from src.agent_scope_intersection import agent_is_passthrough
from src.agent_exchanges import guard as exchange_guard
from src.source_access import outside_text
from src.audit_context import broker_replay
from src.audit_helpers import log_safe
from src.workflows.agent_claims import note_step_refusal
from src.repositories import (
    access_token_repo,
    agents_repo,
    audit_repo,
    chat_session_repo,
    data_apps_repo,
    ticket_repo,
    users_repo,
)

logger = logging.getLogger(__name__)

#: Cap on the SSE bytes mirrored for streaming usage recording — a
#: completion body far past this is pathological; the full mirror stops
#: growing past this point (logged), but usage still survives via the
#: bounded head/tail edges below.
_SSE_USAGE_COLLECT_MAX_BYTES = 8 * 1024 * 1024
#: Size of the head and tail edge buffers kept for EVERY streamed completion,
#: on top of the full mirror above. Anthropic puts usage in ``message_start``
#: (the stream's first bytes) and ``message_delta`` (its last), so 64 KiB at
#: each end is enough to recover tokens, cost, model and stop reason from a
#: stream whose full body blew past the mirror cap — only the content
#: summary is then lost.
_SSE_EDGE_BYTES = 64 * 1024

router = APIRouter(prefix="/api/broker", tags=["broker"])

__all__ = ["router", "_dependant_calls"]

_ADMIN_PATH_PREFIX = "/api/admin/"

#: Read-only methods a brokered admin route may be replayed with. Safe as the
#: read/write boundary because "never mutate on GET" is a repo-wide security
#: invariant (see .claude/skills/agnes-conventions/references/security.md) —
#: state-changing web/API handlers are POST/PUT/PATCH/DELETE by contract.
_ADMIN_READ_METHODS = frozenset({"GET", "HEAD"})


def _broker_admin_reads_enabled() -> bool:
    """Operator switch for replaying read-only admin routes (`chat_broker_admin_reads`).

    Read live per request (`effect="live"` in the switch registry) so an
    operator can turn the surface off without a restart. Default on: the
    replay still runs under the ticket's resolved identity and the route's
    own ``require_admin`` decides — non-admin users and restricted principals
    (AgentPrincipal) get the route's own 403, so the switch
    only widens what an *actual admin's* interactive session may read.
    """
    from app.instance_config import feature_enabled

    return feature_enabled("chat", "broker_admin_reads", env_var="AGNES_CHAT_BROKER_ADMIN_READS", default=True)


def _admin_write_session_eligible(session_id: Any, session_row: Any) -> bool:
    user_id = _replay_actor_user_id(session_id, session_row)
    if not session_id or not user_id:
        return False
    from app.auth.admin_gate import chat_admin_writes_session_eligible

    return chat_admin_writes_session_eligible(str(session_id), str(user_id))


def _normalize_broker_path(raw: Any) -> httpx.URL:
    """Canonicalize an agent-supplied replay path to the EXACT URL the ASGI
    dispatch will route on, pinned to the loopback authority, or 400.

    The admin-route gate and the ``httpx.ASGITransport`` dispatch must decide
    on the *same* path — otherwise a string that reads as non-admin to the
    gate but dispatches to an admin route bypasses the gate (RBAC review on
    #849 reproduced this end-to-end). ASGITransport routes on ``request.url.path``,
    which httpx produces by **percent-decoding and collapsing dot-segments** —
    so a literal check on the raw string diverges from what actually
    dispatches (``/api/sync/tri%67ger`` and ``/api/foo/../sync/trigger`` both
    resolve to ``/api/sync/trigger``).

    The fix: reject authority smuggling on the raw input (absolute URL,
    protocol-relative ``//host``, backslash, percent-encoded ``//``), then
    build the target ``httpx.URL`` ONCE against the pinned loopback host. The
    caller reads ``.path`` from this object for the gate **and** dispatches
    this very object — so the gate and the dispatch cannot diverge for any
    encoding. Query string is preserved; over-blocks at worst.
    """
    parsed = urlsplit(str(raw or ""))
    if parsed.scheme or parsed.netloc:
        raise HTTPException(status_code=400, detail="broker_path_must_be_local")
    path = parsed.path
    # Reject authority smuggling in both literal and percent-decoded forms
    # BEFORE canonicalizing (a leading `//` after decode is a protocol-relative
    # host; backslash is a `/` to some clients).
    for form in (path, unquote(path)):
        if not form.startswith("/") or form.startswith("//") or "\\" in form:
            raise HTTPException(status_code=400, detail="broker_path_must_be_local")
    reconstructed = f"{path}?{parsed.query}" if parsed.query else path
    target = httpx.URL("http://broker-replay" + reconstructed)
    # Dot-segment collapse can't produce a leading `//`, but re-validate the
    # canonical path defensively — it is what the gate and dispatch both use.
    if not target.path.startswith("/") or target.path.startswith("//"):
        raise HTTPException(status_code=400, detail="broker_path_must_be_local")
    return target


def _normalize_upstream_path(path: str) -> str:
    """Canonicalize an upstream Anthropic subpath to the EXACT path the outbound
    httpx request will send on, or 400. Strips trailing slashes and collapses
    duplicate slashes, e.g. ``"/v1/messages/"`` or ``"//v1//messages"`` ->
    ``"/v1/messages"``; a literal ``.``/``..`` dot-segment (or a backslash some
    clients treat as ``/``) is REFUSED, never silently collapsed.

    ``anthropic_proxy`` is registered on a ``{subpath:path}`` wildcard, so
    ``upstream_path`` is whatever raw string the caller put after
    ``/api/broker/anthropic``. Three consumers must decide on the SAME value:
    the per-agent model-allowlist/budget gate, the ``use_dispatcher`` check,
    AND the outbound URL — otherwise the guard and the real destination
    disagree. httpx canonicalizes the URL at send time (collapsing dot-segments
    and duplicate slashes), so a raw ``/v1/./messages`` that a strip-empty-only
    normalizer classifies as NON-message would still reach the real
    ``/v1/messages``, skipping the model allowlist and monthly budget. Rejecting
    dot-segment/backslash smuggling (rather than canonicalizing it to match)
    keeps that guard/destination pair honest and refuses authority-smuggling
    tricks outright. The caller feeds THIS return value to both the gate and the
    outbound request, so they cannot drift apart.
    """
    for form in (path, unquote(path)):
        for seg in form.split("/"):
            if seg in (".", "..") or "\\" in seg:
                raise HTTPException(status_code=400, detail="broker_upstream_path_invalid")
    return "/" + "/".join(seg for seg in path.split("/") if seg)


# Anthropic traffic is always forwarded to this pinned host — the sandbox's
# request never gets to choose where its "anthropic" call actually goes.
_ANTHROPIC_BASE_URL = "https://api.anthropic.com"

# LLM completions routinely run for tens of seconds to minutes; httpx's 5s
# default read timeout makes EVERY real completion fail with httpx.ReadTimeout,
# leaving the sandbox agent with an empty response (chat looks "broken" even
# though isolation/auth are correct). Use a generous read timeout while keeping
# connect/write/pool bounded so a dead upstream still fails fast.
_ANTHROPIC_TIMEOUT = httpx.Timeout(connect=15.0, read=600.0, write=60.0, pool=15.0)

# Keep-alive pool for the LLM forward. The forward used to build a fresh
# ``httpx.AsyncClient`` per request, so every completion paid a new TCP + TLS
# handshake AND took a new source port on the egress NAT. On an instance behind
# a NAT gateway with a small per-VM port allocation (64 is a common default,
# each port held ~2 min after close) the engine's burst of ~20 parallel calls at
# the start of a turn exhausted the ports: new SYNs were dropped and a fifth of
# the calls died as a 15 s ConnectTimeout.
#
# - ``max_keepalive_connections=32``: a turn opens with a burst of ~20 parallel
#   calls; 32 idle connections cover one burst plus a second concurrent turn.
#   Keeping a connection idle never costs more NAT ports than closing it --
#   a closed connection holds its port for the NAT's TIME_WAIT anyway.
# - ``keepalive_expiry=240``: longer than the ~2 min a NAT keeps a CLOSED
#   connection's port reserved. With a shorter expiry the pool gives its
#   connections up while their ports are still held, and the next burst has to
#   dial fresh ones into an exhausted NAT: measured on a live instance, an
#   expiry of 60 s left a burst 130 s later as badly off as no pool at all. The
#   upstream keeps an idle connection open for well over 5 min (measured) and
#   closes it cleanly; a connection it closed anyway is detected on checkout and
#   replaced, so staying below its idle close only saves a reconnect.
# - ``max_connections=None``: no cap on concurrent connections, exactly as
#   before. A completion streams for minutes, so a cap would queue unrelated
#   users' calls behind long answers and fail them with PoolTimeout.
_UPSTREAM_LIMITS = httpx.Limits(max_connections=None, max_keepalive_connections=32, keepalive_expiry=240.0)

# HTTP/2 on the upstream client. The keep-alive pool alone did not survive a
# real chat burst behind a NAT gateway that admits only ~32 concurrent new
# connections per VM to one destination: a few concurrent sessions sent
# hundreds of calls a minute, far more than 32 in flight at once, and every
# call past the idle pool dialled a connection the NAT then dropped (15 s
# ConnectTimeout). Over HTTP/2 every concurrent call to one upstream is a
# stream on ONE connection -- measured on such an instance, 150 concurrent
# calls all succeeded over a single connection where HTTP/1.1 lost 117 of
# them. ALPN picks the protocol per origin, so an upstream that does not offer
# h2 (a dispatcher over plain http://, a TLS endpoint without h2) keeps
# HTTP/1.1 through the same client with no configuration.
#
# One HTTP/2 hazard is handled here rather than accepted: while the first
# connection to an origin is still being dialled, httpcore queues every other
# call on it, and when that connect fails each queued call dials again in
# turn, under the connection's lock -- a burst of N calls during a blackholed
# connect took N x 15 s to fail instead of 15 s. ``_FailTogetherConnection``
# hands the failure to every call queued on the attempt, so a failed connect
# costs every one of them the same single connect timeout it did on HTTP/1.1.


class _FailTogetherConnection(httpcore.AsyncHTTPConnection):
    """A connection whose failed connect fails every call queued on it.

    httpcore serialises calls on a not-yet-connected connection behind its
    request lock and lets each one re-dial after the first failed. Remembering
    the failure makes the waiters raise it too; a connection is never reused
    after a failed connect (httpcore expires it), so the memory never outlives
    the one attempt. A cancelled connect is not a failure of the upstream and is
    not remembered -- the next waiter dials itself."""

    _connect_error: Exception | None = None

    async def _connect(self, request: httpcore.Request) -> httpcore.AsyncNetworkStream:
        failed = self._connect_error
        if failed is not None:
            # A fresh instance of the same class: httpx maps httpcore's
            # exception types onto its own, so the caller sees the same
            # ``httpx.ConnectTimeout`` / ``ConnectError`` the first call did.
            raise type(failed)(*failed.args)
        try:
            return await super()._connect(request)
        except Exception as exc:
            self._connect_error = exc
            raise


class _UpstreamPool(httpcore.AsyncConnectionPool):
    def create_connection(self, origin: httpcore.Origin) -> httpcore.AsyncConnectionInterface:
        return _FailTogetherConnection(
            origin=origin,
            ssl_context=self._ssl_context,
            keepalive_expiry=self._keepalive_expiry,
            http1=self._http1,
            http2=self._http2,
            retries=self._retries,
            local_address=self._local_address,
            uds=self._uds,
            network_backend=self._network_backend,
            socket_options=self._socket_options,
        )


class _UpstreamTransport(httpx.AsyncHTTPTransport):
    """httpx's own transport over :class:`_UpstreamPool`, HTTP/2 enabled.

    Direct connections only: a proxy configured through the environment is
    mounted by the client as its own, more specific transport (built with the
    client's ``http2``/``limits``) and does not reach this one. That path does
    not need the fix: httpcore gives every call through an HTTP(S) proxy its
    own tunnel and never queues a call on a tunnel still being dialled, so a
    burst whose proxy connect fails already fails together
    (``test_calls_through_an_unresponsive_proxy_fail_together``). A SOCKS proxy
    needs ``socksio``, which is not installed, so the client cannot be built
    with one at all -- exactly as before HTTP/2. ``http1`` and
    ``network_backend`` exist for the tests (h2c prior knowledge, a scripted
    network)."""

    def __init__(
        self,
        *,
        limits: httpx.Limits,
        http1: bool = True,
        network_backend: Any = None,
    ) -> None:
        super().__init__(http2=True, http1=http1, limits=limits)
        self._pool = _UpstreamPool(
            ssl_context=httpx.create_ssl_context(),
            max_connections=limits.max_connections,
            max_keepalive_connections=limits.max_keepalive_connections,
            keepalive_expiry=limits.keepalive_expiry,
            http1=http1,
            http2=True,
            network_backend=network_backend,
        )


def _upstream_transport() -> httpx.AsyncBaseTransport:
    return _UpstreamTransport(limits=_UPSTREAM_LIMITS)


# One client per event loop: an httpx pool's connections and locks belong to
# the loop that opened them. Production runs one loop per process, so this is
# one client per process; a caller that runs each call under ``asyncio.run``
# (the test suite) gets a fresh one per loop instead of a pool bound to a loop
# that no longer exists. The client holds no per-upstream state -- timeout and
# TLS config are the same for Anthropic, Vertex and the dispatcher, and httpx
# pools per origin -- so one client serves all three.
#
# A plain dict, pruned of closed loops on every lookup, rather than a
# WeakKeyDictionary: a pooled connection's transport references its loop, so
# the client (the value) would keep its own key alive and a short-lived loop's
# pool and sockets would never be released.
_upstream_clients: dict[asyncio.AbstractEventLoop, httpx.AsyncClient] = {}


def _upstream_client() -> httpx.AsyncClient:
    """The process-wide keep-alive client for the LLM forward, created lazily.

    Never ``aclose()`` it on a request path -- close the RESPONSE, which hands
    the connection back to the pool. The lifespan closes it at shutdown
    (:func:`close_upstream_clients`)."""
    loop = asyncio.get_running_loop()
    for stale in [lp for lp in _upstream_clients if lp.is_closed()]:
        # Its loop is gone, so it cannot be awaited closed; dropping the last
        # reference lets its sockets be collected instead of held forever.
        del _upstream_clients[stale]
    client = _upstream_clients.get(loop)
    if client is None or getattr(client, "is_closed", False):
        client = httpx.AsyncClient(
            timeout=_ANTHROPIC_TIMEOUT,
            # ``limits`` and ``http2`` configure the proxy transport the client
            # mounts from the environment (``https://`` beats ``all://``, so a
            # configured proxy still wins); direct traffic goes through the
            # ``all://`` mount, which carries both itself.
            limits=_UPSTREAM_LIMITS,
            http2=True,
            mounts={"all://": _upstream_transport()},
        )
        _upstream_clients[loop] = client
    return client


async def close_upstream_clients() -> None:
    """Close the running loop's shared LLM-forward client (app shutdown)."""
    client = _upstream_clients.pop(asyncio.get_running_loop(), None)
    if client is not None:
        await client.aclose()


# A connect that failed never put a byte of the request on the wire, so
# re-dialling is safe. ONE retry: a single NAT or DNS hiccup should not fail a
# chat turn, but an upstream that is really down must still surface as the
# typed 503 within about two connect timeouts, not after a long hidden stall.
# Nothing that fails later -- a write, a read, a protocol error -- is replayed:
# the upstream may already be processing, and billing, the request.
#
# Over HTTP/2 the re-dial is cheap: the calls whose connect failed together
# (``_FailTogetherConnection``) re-dial onto ONE new connection, so a burst
# costs the upstream one extra connection attempt rather than one per call.
# That is why it stays: on HTTP/1.1 behind an exhausted NAT the re-dial
# doubled the SYNs of a burst the NAT was already dropping, which is no longer
# the shape of a failure here.
_CONNECT_RETRY_ERRORS = (httpx.ConnectTimeout, httpx.ConnectError)
_MAX_CONNECT_RETRIES = 1
_CONNECT_RETRY_BASE_DELAY_SEC = 0.25


def _connect_retry_delay() -> float:
    """Jittered pause before re-dialling, so a burst of calls that hit the
    same NAT stall together do not re-dial in lockstep."""
    return _CONNECT_RETRY_BASE_DELAY_SEC + random.uniform(0.0, 0.5)


# How much of an upstream 4xx error message the broker logs. The ledger keeps
# only the status code, so without the provider's own message a refused call
# (a malformed conversation, an unknown model) was undiagnosable after the
# fact. Only the error's ``type`` and ``message`` are logged, never the
# request, which carries the conversation.
_UPSTREAM_ERROR_LOG_MAX_CHARS = 300
# A provider can quote part of the request back in its error message (a bad
# field value, a snippet of content). Anything quoted is replaced before the
# message is logged, so what remains is the provider's own wording: field
# paths, limits, codes. Three single-character negated classes, so the scan is
# linear in the message length.
_QUOTED_SPAN_RE = re.compile(r'"[^"]*"|\'[^\']*\'|`[^`]*`')

# Upstream statuses worth one more attempt before the caller sees a failure.
# ONLY 429: the provider rejected the request without processing it (a Vertex
# per-minute token/request quota is the common one), so replaying it is safe
# and usually succeeds within seconds. Agnes's OWN 429 — the per-agent
# ``budget_exhausted`` refusal — is raised as an HTTPException far above this
# point and deliberately carries no Retry-After so nothing auto-retries it; it
# never reaches this forward, and must not be added here.
_RETRYABLE_UPSTREAM_STATUSES = (429,)
# Two retries = three attempts total. Bounded low on purpose: a chat turn is
# interactive, and a quota that is still exhausted after ~3s of waiting is a
# capacity problem the operator needs to see, not one to hide behind a longer
# stall.
_MAX_UPSTREAM_RETRIES = 2
# Honour the provider's own Retry-After, but never stall an interactive turn
# for longer than this — a 60s Retry-After is a signal to give up and say so,
# not to freeze the UI for a minute.
_RETRY_AFTER_CAP_SEC = 10.0
_RETRY_BASE_DELAY_SEC = 0.5

# Response headers worth forwarding back to the in-sandbox SDK. The SDK's own
# retry logic reads Retry-After; without it, it backs off blind. The
# anthropic-ratelimit-* family is what a client uses to pace itself before
# hitting the wall at all. Everything else stays dropped — forwarding
# content-length/content-encoding from a response we may have re-read would
# corrupt the body, so this is an allowlist, never a copy-all.
_FORWARDED_RESPONSE_HEADER_PREFIXES = ("anthropic-ratelimit-",)
_FORWARDED_RESPONSE_HEADERS = ("retry-after", "x-agnes-admin-change")


def _passthrough_response_headers(resp: httpx.Response) -> Dict[str, str]:
    """Rate-limit headers from ``resp`` that the caller should see verbatim."""
    out: Dict[str, str] = {}
    for key, value in resp.headers.items():
        lowered = key.lower()
        if lowered in _FORWARDED_RESPONSE_HEADERS or lowered.startswith(_FORWARDED_RESPONSE_HEADER_PREFIXES):
            out[key] = value
    return out


def _retry_after_seconds(resp: httpx.Response, attempt: int) -> float:
    """How long to wait before retrying ``resp``.

    Prefers the provider's own ``Retry-After`` (delta-seconds form, which is
    what Vertex and the Anthropic API both send), clamped to
    ``_RETRY_AFTER_CAP_SEC``. Falls back to exponential backoff with jitter so
    several sandboxes hitting the same quota ceiling don't retry in lockstep.
    """
    raw = resp.headers.get("retry-after", "")
    try:
        wait = float(raw)
    except (TypeError, ValueError):
        wait = -1.0
    if wait < 0:
        wait = _RETRY_BASE_DELAY_SEC * (2**attempt)
    return min(max(wait, 0.0), _RETRY_AFTER_CAP_SEC) + random.uniform(0, 0.25)


def _add_anthropic_beta(headers: Dict[str, str], beta: str) -> None:
    """Ensure ``beta`` is present in the ``anthropic-beta`` header, appending to
    any value the in-sandbox SDK already set rather than overwriting it. The
    header lookup is case-insensitive (the SDK may send ``Anthropic-Beta``)."""
    for key in list(headers.keys()):
        if key.lower() == "anthropic-beta":
            existing = [v.strip() for v in headers[key].split(",") if v.strip()]
            if beta not in existing:
                existing.append(beta)
            headers[key] = ", ".join(existing)
            return
    headers["anthropic-beta"] = beta


def require_broker_ticket(request: Request) -> Dict[str, Any]:
    """Resolve the bearer ticket on the request. 401s if missing/unknown/expired.

    Plain ``def`` (not ``async def``) so FastAPI offloads it to the anyio
    thread pool — the body does a synchronous ``ticket_repo().resolve`` DB
    read that must not run on the single uvicorn event loop (Tier 1, PR #188).
    """
    dependency_started_ns = monotonic_ns()
    auth = request.headers.get("authorization", "")
    token = auth[7:] if auth.lower().startswith("bearer ") else ""
    if not token:
        raise HTTPException(status_code=401, detail="missing_broker_ticket")
    row = ticket_repo().resolve(token)
    if row is None:
        raise HTTPException(status_code=401, detail="invalid_or_expired_ticket")
    row.pop("_broker_native_session", None)
    from app.chat import channel_turns

    refusal = channel_turns.gate_broker_ticket(row)
    if refusal is not None:
        raise HTTPException(status_code=401, detail=refusal)
    from app.auth.run_identity import (
        AGENT_PAUSED,
        RUN_REFUSAL_HEADER,
        TASK_YIELDED,
        agent_is_paused,
        session_run_is_yielded,
    )
    from src.workflows.agent_claims import ticket_refusal, ticket_session

    session = ticket_session(row)
    from app.chat.copilot_gateway_authority import GATEWAY_PROTOCOL_VERSION, GATEWAY_REF_PREFIX, GATEWAY_SCOPE_PREFIX

    gateway_route = request.url.path.startswith("/api/broker/copilot-gateway/")
    gateway_scope = isinstance(row.get("scope"), str) and row["scope"].startswith(GATEWAY_SCOPE_PREFIX)
    current_session = session if session is not None else chat_session_repo().get_session(row.get("session_id"))
    reference = getattr(current_session, "sandbox_id", None)
    gateway_session = getattr(current_session, "relay_protocol_version", None) == GATEWAY_PROTOCOL_VERSION or (
        isinstance(reference, str) and reference.startswith(GATEWAY_REF_PREFIX)
    )
    if gateway_route or gateway_scope or gateway_session:
        _deny_gateway_ticket_scope(row, expected_gateway=gateway_route or gateway_session)
    if row.get("scope") in ("main", "llm") and getattr(current_session, "relay_protocol_version", None) is None:
        row["_broker_native_session"] = current_session
    if session is not None and agent_is_paused(getattr(session, "agent_id", None)):
        note_step_refusal(row.get("session_id"), AGENT_PAUSED)
        raise HTTPException(status_code=403, detail=AGENT_PAUSED)
    if session_run_is_yielded(row.get("session_id")):
        note_step_refusal(row.get("session_id"), TASK_YIELDED)
        raise HTTPException(status_code=403, detail=TASK_YIELDED, headers={RUN_REFUSAL_HEADER: TASK_YIELDED})
    step_refusal = ticket_refusal(row)
    if step_refusal is not None:
        log_safe(
            user_id=_replay_actor_user_id(row.get("session_id")),
            action="broker_workflow_step_rejected",
            params={"reason": step_refusal, "scope": row.get("scope"), "session_id": row.get("session_id")},
            result="denied",
            client_kind="broker",
        )
        note_step_refusal(row.get("session_id"), step_refusal)
        raise HTTPException(status_code=403, detail=step_refusal)
    from app.chat.copilot_policy import FAST_CONVERSATION_SCOPE

    if row.get("scope") == FAST_CONVERSATION_SCOPE:
        request.state.copilot_broker_dependency_timing = (dependency_started_ns, monotonic_ns())
    return row


def _deny_gateway_ticket_scope(row: dict[str, Any], *, expected_gateway: bool) -> None:
    from app.chat.copilot_gateway_authority import GATEWAY_SCOPE_PREFIX

    gateway_scope = isinstance(row.get("scope"), str) and row["scope"].startswith(GATEWAY_SCOPE_PREFIX)
    note_step_refusal(row.get("session_id"), "ticket_scope_mismatch")
    log_safe(
        action="broker_ticket_scope_mismatch",
        params={
            "expected_scope": "copilot_gateway" if expected_gateway else "native",
            "actual_scope": "copilot_gateway" if gateway_scope else "native",
            "session_id": row.get("session_id"),
        },
        result="denied",
        client_kind="broker",
    )
    raise HTTPException(status_code=401, detail="ticket_scope_mismatch")


def _require_scope(row: Dict[str, Any], *scopes: str) -> None:
    """Hard-deny (401) + audit a ticket presented against the wrong-scope route.

    A ticket minted for the MCP loopback must never authenticate the main
    CLI's broker route and vice versa — the spawn-time scope is the
    contract, not the identity behind it.

    Several scopes may be listed for a route that more than one kind of caller
    legitimately reaches. `anthropic_proxy` is the only such route: `main` is
    the native chat sandbox's general ticket, and `llm` is the embedded
    engine's LLM-ONLY ticket, which deliberately does not open `agnes-api`.
    Listing scopes here rather than widening a scope's meaning keeps the
    narrower ticket narrow.
    """
    if row.get("scope") not in scopes:
        note_step_refusal(row.get("session_id"), "ticket_scope_mismatch")
        try:
            audit_repo().log(
                action="broker_ticket_scope_mismatch",
                params={
                    "expected_scope": "|".join(scopes),
                    "actual_scope": row.get("scope"),
                    "session_id": row.get("session_id"),
                },
                result="denied",
                client_kind="broker",
            )
        except Exception:
            # Audit logging must never break the deny path itself.
            pass
        raise HTTPException(status_code=401, detail="ticket_scope_mismatch")


_ACTION_MODE_PATH = re.compile(
    r"^/api/mcp/passthrough/(?:tools|tools/[^/]+/call|sources/[^/]+|instructions)$"
    r"|^/api/workflow-steps/data/(?:query|search|read)$",
)


def _mint_identity_jwt(session_id: str, *, admin_gate_closed: bool = True) -> str:
    """Mint the JWT the replayed request runs under, for the ticket's session.

    - **Solo session with an agent** (V1d): a deleted/missing agent fails
      CLOSED (401 ``ticket_agent_not_found`` — it must not regain the
      owner's full authority via the fall-through). A live agent that is
      not explicitly all-``'all'`` (``agent_is_passthrough``) — including a
      misconfigured/unknown mode value — mints an ``agent_session`` JWT
      (``mint_agent_session_jwt``). No-baked-in-authority contract: the resolver rebuilds owner-grants ∩
      agent-scope live, per request. Only an explicit all-``'all'`` agent
      (every user's lazily-seeded default) — and only on a session whose
      user IS the agent's owner — falls through to the plain owner-identity
      branch below so web chat's JWT shape is unchanged (identical authority
      either way; an optimization, not a security exception). A session
      whose user is NOT the owner (Slack channel binding: the mentioner)
      always takes the agent-session path, or the turn would run with the
      mentioning user's own authority instead of the agent's.
    - **Solo session, no narrowing agent**: resolve the owner via the
      dual-backend chat-session + users lookup and mint an ordinary
      identity JWT.

    Both carry ``chat_session_id`` so ``execute_query``'s per-session
    BigQuery budget accounting works identically to a direct call.
    """
    session = chat_session_repo().get_session(session_id)
    if session is None:
        raise HTTPException(status_code=401, detail="ticket_session_not_found")
    if getattr(session, "channel_thread_id", None):
        from app.chat import channel_turns

        seat_token = channel_turns.mint_seat_identity_jwt(session_id)
        if seat_token is None:
            raise HTTPException(status_code=401, detail="channel_turn_not_running")
        return seat_token
    agent_id = getattr(session, "agent_id", None)
    agent = None
    if agent_id:
        agent = agents_repo().get_by_id(agent_id, include_managed=True)
        if agent is None or agent.get("deleted_at") is not None:
            # Fail CLOSED, mirroring pat_resolver: a session attributed to a
            # deleted/missing agent must not silently regain the owner's
            # full authority via the plain-identity fall-through below.
            raise HTTPException(status_code=401, detail="ticket_agent_not_found")
        if is_action_mode_session(session) or not agent_is_passthrough(agent):
            # Anything that is not an explicit all-'all' agent — including a
            # misconfigured/unknown mode value — takes the enforced
            # agent-session path; the resolver rebuilds the intersection
            # live and fails closed on bad rows.
            return mint_agent_session_jwt(session_id)
    user = users_repo().get_by_email(session.user_email)
    if user is None:
        raise HTTPException(status_code=401, detail="ticket_user_not_found")
    if agent is not None and str(user["id"]) != str(agent.get("owner_user_id")):
        # An all-'all' agent on a session whose user is NOT the agent's owner
        # (a Slack channel binding: the session user is the MENTIONER). The
        # passthrough optimization's premise — "identical authority either
        # way" — holds only when session user == owner; a plain identity JWT
        # here would run the agent's turn with the mentioning user's own
        # authority (admin short-circuit included). Take the enforced
        # agent-session path so the turn carries the OWNER-derived
        # AgentPrincipal regardless of who mentioned the bot.
        return mint_agent_session_jwt(session_id)
    # scope="chat" is what makes `_stash_chat_session_id_from_token` stash the
    # chat_session_id that `execute_query`'s per-session BigQuery budget keys
    # off — it ignores the claim without that scope. The pre-broker solo token
    # (`mint_session_jwt`) carried it; keep it so the scan-budget cap still
    # applies to brokered solo sessions. (security review on #849)
    extra_claims: dict[str, Any] = {"scope": "chat", "chat_session_id": session_id}
    if admin_gate_closed:
        extra_claims[ADMIN_GATE_CLOSED_CLAIM] = True
    from src.source_access.channel_reach import channel_claims

    extra_claims.update(channel_claims(session))
    return create_access_token(user_id=user["id"], email=user["email"], extra_claims=extra_claims)


class _BrokerReplayApp:
    def __init__(self, app: Any, session_id: str) -> None:
        self.app = app
        self.session_id = session_id

    async def __call__(self, scope, receive, send) -> None:
        with broker_replay(self.session_id):
            await self.app(scope, receive, send)


def _replay_actor_user_id(session_id: str | None, session: Any = None) -> str | None:
    try:
        if session is None and session_id:
            session = chat_session_repo().get_session(session_id)
        if session is None:
            return None
        if getattr(session, "channel_thread_id", None):
            from app.chat import channel_turns

            actor = channel_turns.running_turn_actor(session.id)
            return str(actor["id"]) if actor else None
        user = users_repo().get_by_email(session.user_email)
        return str(user["id"]) if user else None
    except Exception:
        logger.warning("broker audit actor lookup failed for session %s", session_id, exc_info=True)
        return None


async def _replay(request: Request, row: Dict[str, Any], body: Dict[str, Any]) -> httpx.Response:
    """Replay a ``{method, path, body}`` request in-process under a freshly
    minted session JWT for the ticket's resolved identity.

    Uses ``request.app`` (the exact FastAPI instance that received this
    broker call) for the ASGI transport, so the replay always targets the
    same app/config/DB the broker itself is running against — no reliance
    on a module-level app singleton.
    """
    method = str(body.get("method") or "GET").upper()

    # Canonicalize the agent-supplied path FIRST into the exact URL the ASGI
    # dispatch routes on, and read the gate's path from that same object — so
    # an absolute-URL / protocol-relative / percent-encoded / dot-segment path
    # can't defeat the gate while still hitting the real handler (RBAC review on
    # #849). A smuggling attempt is a probe → audit + 400.
    try:
        target = _normalize_broker_path(body.get("path"))
    except HTTPException:
        log_safe(
            user_id=await asyncio.to_thread(_replay_actor_user_id, row.get("session_id")),
            action="broker_path_rejected",
            params={"raw_path": str(body.get("path"))[:200], "session_id": row.get("session_id")},
            result="denied",
            client_kind="broker",
        )
        raise

    # The gate decides on the SAME canonical path the dispatch will use
    # (``target.path`` is exactly ``request.url.path`` at replay time).
    match_path = target.path

    if "_session" in row:
        session_row = row["_session"]
    else:
        session_row = await asyncio.to_thread(lambda: chat_session_repo().get_session(row["session_id"]))
    if is_action_mode_session(session_row) and not (
        row.get("scope") == "mcp" and method in ("GET", "POST") and _ACTION_MODE_PATH.match(match_path)
    ):
        log_safe(
            user_id=await asyncio.to_thread(_replay_actor_user_id, row.get("session_id"), session_row),
            action="broker_action_mode_path_rejected",
            params={"path": match_path, "method": method, "session_id": row.get("session_id")},
            result="denied",
            client_kind="broker",
        )
        await asyncio.to_thread(note_step_refusal, row.get("session_id"), "action_mode_path_forbidden")
        raise HTTPException(status_code=403, detail="action_mode_path_forbidden")
    if outside_text.refuses_replay(session_row, method, match_path):
        await asyncio.to_thread(
            log_safe,
            action="broker_outside_text_write_rejected",
            params={"path": match_path, "method": method, "session_id": row.get("session_id")},
            result="denied",
            client_kind="broker",
        )
        raise HTTPException(status_code=403, detail=outside_text.REFUSAL_CODE)
    if await asyncio.to_thread(exchange_guard.refuses_replay, row.get("session_id"), method, match_path):
        log_safe(
            action="broker_exchange_answer_write_rejected",
            params={"path": match_path, "method": method, "session_id": row.get("session_id")},
            result="denied",
            client_kind="broker",
        )
        raise HTTPException(status_code=403, detail=exchange_guard.REFUSAL_CODE)

    # Admin mutations are never brokered — refuse before touching identity,
    # regardless of whether the resolved identity is itself an admin. The
    # `/api/admin/` prefix is a fast-path; route introspection is the real
    # gate and catches admin routes at any path (§11). Read-only (GET/HEAD)
    # admin routes are the deliberate exception (switchable): they replay
    # under the resolved identity and the route's own `require_admin` decides
    # live — so `agnes admin list-users`/`list-tables` work for an actual
    # admin in chat, while a non-admin or an AgentPrincipal still gets 403
    # from the route itself, and mutations stay interactive-only. The
    # allowance is scoped to the MAIN ticket (the CLI's leg): the MCP
    # subprocess has no admin commands, so its narrower ticket keeps the
    # pre-existing full refusal — least privilege over symmetry (Devin
    # review on this PR).
    if _route_requires_session_token(request.app, method, match_path):
        log_safe(
            user_id=await asyncio.to_thread(_replay_actor_user_id, row.get("session_id"), session_row),
            action="broker_session_route_rejected",
            params={"path": match_path, "method": method, "session_id": row.get("session_id")},
            result="denied",
            client_kind="broker",
        )
        raise HTTPException(status_code=403, detail="interactive_session_required")

    is_admin_route = match_path.startswith(_ADMIN_PATH_PREFIX) or _route_requires_admin(request.app, method, match_path)
    admin_read_allowed = method in _ADMIN_READ_METHODS and row.get("scope") == "main" and _broker_admin_reads_enabled()
    admin_write_replayable = (
        is_admin_route
        and not admin_read_allowed
        and method not in _ADMIN_READ_METHODS
        and row.get("scope") == "main"
        and await asyncio.to_thread(_admin_write_session_eligible, row.get("session_id"), session_row)
    )
    if is_admin_route and not (admin_read_allowed or admin_write_replayable):
        log_safe(
            user_id=await asyncio.to_thread(_replay_actor_user_id, row.get("session_id"), session_row),
            action="broker_admin_route_rejected",
            params={"path": match_path, "method": method, "session_id": row.get("session_id")},
            result="denied",
            client_kind="broker",
        )
        raise HTTPException(status_code=403, detail="admin_mutations_require_interactive_auth")

    jwt_token = _mint_identity_jwt(
        row["session_id"], admin_gate_closed=not (is_admin_route and method in _ADMIN_READ_METHODS)
    )
    transport = httpx.ASGITransport(app=_BrokerReplayApp(request.app, row["session_id"]))
    import contextlib

    from src.workflows.agent_claims import refresh_ticket_refusal, request_state

    if "_step_refusal" in row:
        fresh = await asyncio.to_thread(refresh_ticket_refusal, row)
        if fresh is not None:
            log_safe(
                user_id=await asyncio.to_thread(_replay_actor_user_id, row.get("session_id"), session_row),
                action="broker_workflow_step_rejected",
                params={"reason": fresh, "scope": row.get("scope"), "session_id": row.get("session_id")},
                result="denied",
                client_kind="broker",
            )
            await asyncio.to_thread(note_step_refusal, row.get("session_id"), fresh)
            raise HTTPException(status_code=403, detail=fresh)
    shared = {"refusal": row["_step_refusal"]} if "_step_refusal" in row else {}
    scope = (
        request_state(row.get("session_id"), row["_session"], **shared)
        if "_session" in row
        else contextlib.nullcontext()
    )
    async with httpx.AsyncClient(transport=transport, base_url="http://broker-replay") as client:
        with scope:
            resp = await client.request(
                method,
                target,
                headers={"Authorization": f"Bearer {jwt_token}"},
                json=body.get("body"),
            )
    if is_admin_route and method in _ADMIN_READ_METHODS:
        log_safe(
            user_id=await asyncio.to_thread(_replay_actor_user_id, row.get("session_id"), session_row),
            action="broker_admin_read_replayed",
            params={
                "path": match_path,
                "method": method,
                "session_id": row.get("session_id"),
                "status": resp.status_code,
            },
            result="success" if resp.status_code < 400 else "denied",
            client_kind="broker",
        )
    return resp


def _to_response(resp: httpx.Response, extra_headers: Optional[Dict[str, str]] = None) -> Response:
    response = Response(
        content=resp.content,
        status_code=resp.status_code,
        media_type=resp.headers.get("content-type"),
    )
    # Retry-After / anthropic-ratelimit-* first, so an Agnes-issued header of
    # the same name (budget_headers) still wins — the per-agent budget refusal
    # deliberately controls its own Retry-After semantics.
    for key, value in _passthrough_response_headers(resp).items():
        response.headers[key] = value
    for key, value in (extra_headers or {}).items():
        response.headers[key] = value
    return response


def _agent_and_caller_for_ticket(
    row: Dict[str, Any], session: Any = None
) -> "tuple[Optional[Dict[str, Any]], Optional[str]]":
    """Resolve the ticket's chat session once and return ``(agent_row,
    caller_user_id)``.

    Synchronous throughout, so a caller on a request path must run it in a
    worker thread (``asyncio.to_thread``) and never on the event loop: the API
    process is a single uvicorn worker, so a blocking repo read here stalls
    every OTHER in-flight request too, not just this one.

    ``session`` lets a caller that already holds the row (``anthropic_proxy``
    resolves it for the ``llm`` ticket scope's session-existence check) hand it
    in rather than pay a second round-trip for the same row on every
    completion. Same row by construction — same ``row["session_id"]``, same
    repo, microseconds earlier in the same request; ``None`` keeps the original
    self-resolving behaviour.

    ``agent_row`` is ``None`` when there is nothing to resolve
    (Slack/legacy sessions with no ``agent_id``, or a session that no
    longer exists). Callers must treat that as "behave exactly as before
    this feature existed" — no policy/ledger/budget enforcement runs for
    those sessions.

    ``caller_user_id`` (C2.4, per-caller usage attribution) is the session's
    own ``user_email`` — set SERVER-SIDE at session-creation time
    (``ChatManager.create_session`` for native chat/agent sessions,
    ``app.api.kai._create_session_and_credential`` for the embedded turn
    engine's ``llm``-scoped ticket) — resolved to a user id. It is never
    re-derived from anything the ticket-holder (sandbox relay or engine)
    could shape, so it cannot be spoofed by the caller's own request. For a
    session running a SHARED agent (C2.3) this is the grantee actually
    driving the turn, not the agent's owner — the whole point of
    attributing usage to the caller rather than the agent. ``None`` when
    the session's named user no longer resolves to a live account.

    Caches nothing beyond the single caller's request — one DB round-trip
    (session lookup, shared by both halves) plus, when there IS a bound
    agent, one more for the agent row and one for the caller's user row —
    matching the per-request caching note in the task brief
    (``anthropic_proxy`` calls this once and reuses the result for both the
    pre-forward checks and the post-response usage recording)."""
    session_id = row.get("session_id")
    if not session_id:
        return None, None
    if session is None:
        session = chat_session_repo().get_session(session_id)
    if session is None:
        return None, None
    agent_id = getattr(session, "agent_id", None)
    agent_row = agents_repo().get_by_id(agent_id, include_managed=True) if agent_id else None
    if agent_row is not None:
        from app.chat.copilot_choice import effective_agent

        agent_row = effective_agent(agent_row, session)
    if agent_row is None:
        # No bound agent → both halves of the result are unused downstream
        # (every `caller_user_id` consumer sits behind `agent_row is not
        # None`). Return before the user lookup so an agent-less session
        # costs exactly what it did before this feature existed.
        return None, None
    if getattr(session, "channel_thread_id", None):
        from app.chat import channel_turns

        actor = channel_turns.running_turn_actor(session_id)
        return agent_row, (actor["id"] if actor else None)
    caller = users_repo().get_by_email(session.user_email)
    caller_user_id = caller["id"] if caller else None
    return agent_row, caller_user_id


@router.post("/copilot-background", include_in_schema=False)
async def copilot_background(request: Request, row: dict[str, Any] = Depends(require_broker_ticket)) -> dict[str, Any]:
    _require_scope(row, "main")
    return await _copilot_background_request(request, row)


async def _copilot_background_request(request: Request, row: dict[str, Any]) -> dict[str, Any]:
    from app.chat import copilot_background_runs
    from src.repositories.copilot_background_runs_pg import BackgroundRunRefused

    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > 60000:
            raise HTTPException(status_code=413, detail={"code": "background_invalid_request"})
        body.extend(chunk)
    try:
        payload = json.loads(body)
        if (
            not isinstance(payload, dict)
            or set(payload) != {"operation", "goal", "invocation_id", "expected_turn_id"}
            or payload["operation"] not in {"start", "update"}
            or not isinstance(payload["expected_turn_id"], str)
            or not 1 <= len(payload["expected_turn_id"]) <= 128
        ):
            raise ValueError
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail={"code": "background_invalid_request"}) from None
    try:
        result = await asyncio.to_thread(
            copilot_background_runs.start if payload["operation"] == "start" else copilot_background_runs.update,
            row,
            payload["goal"],
            payload["invocation_id"],
            payload["expected_turn_id"],
            lambda: require_broker_ticket(request),
        )
    except BackgroundRunRefused as exc:
        raise HTTPException(status_code=409, detail={"code": exc.code}) from exc
    log_safe(
        user_id=await asyncio.to_thread(_replay_actor_user_id, row.get("session_id")),
        action="agent.background_run.request",
        resource="chat:" + str(row.get("session_id")),
        client_kind="broker",
        params={
            "session_id": row.get("session_id"),
            "run_id": result.get("run_id"),
            "operation": payload["operation"],
            "state": result.get("status", result.get("state")),
        },
    )
    return result


@router.post("/agnes-api")
async def agnes_api(request: Request, row: Dict[str, Any] = Depends(require_broker_ticket)) -> Response:
    """Replay a main-CLI request under the ticket's resolved identity."""
    _require_scope(row, "main")
    body = await request.json()
    resp = await _replay(request, row, body)
    return _to_response(resp)


@router.post("/agnes-mcp")
async def agnes_mcp(request: Request, row: Dict[str, Any] = Depends(require_broker_ticket)) -> Response:
    """Replay an MCP-subprocess request under the ticket's resolved identity."""
    _require_scope(row, "mcp")
    body = await request.json()
    resp = await _replay(request, row, body)
    return _to_response(resp)


@router.post("/agnes-foundation")
async def agnes_foundation(request: Request, row: Dict[str, Any] = Depends(require_broker_ticket)) -> Response:
    """Forward the native sandbox's Streamable-HTTP MCP request to Agnes's foundation MCP server.

    Gated on the ``foundation_mcp`` ticket scope, which no other broker route
    accepts. The request runs as the chat's own identity (a restricted
    ``AgentPrincipal`` for a scope-limited agent session) with every
    ``require_admin`` route closed to it.
    """
    _require_scope(row, "foundation_mcp")
    if is_action_mode_session(await asyncio.to_thread(lambda: chat_session_repo().get_session(row["session_id"]))):
        await asyncio.to_thread(note_step_refusal, row.get("session_id"), "action_mode_path_forbidden")
        raise HTTPException(status_code=403, detail="action_mode_path_forbidden")
    outside_session = await asyncio.to_thread(lambda: chat_session_repo().get_session(row["session_id"]))
    outside_refused = await asyncio.to_thread(
        outside_text.refused_tool_calls, request.app, outside_session, await request.body()
    )
    if outside_refused:
        await asyncio.to_thread(
            log_safe,
            action="broker_outside_text_write_rejected",
            params={"tools": [name for _id, name in outside_refused][:10], "session_id": row.get("session_id")},
            result="denied",
            client_kind="broker",
        )
        answers = outside_text.refusal_response(outside_refused)
        return JSONResponse(answers if len(answers) > 1 else answers[0])
    refused = await asyncio.to_thread(
        exchange_guard.refused_tool_calls, request.app, row.get("session_id"), await request.body()
    )
    if refused:
        log_safe(
            action="broker_exchange_answer_write_rejected",
            params={"tools": [name for _id, name in refused if name][:10], "session_id": row.get("session_id")},
            result="denied",
            client_kind="broker",
        )
        answers = exchange_guard.refusal_response(refused)
        return JSONResponse(answers if len(answers) > 1 else answers[0])
    from app.api import sandbox_foundation

    token = await asyncio.to_thread(sandbox_foundation._mint_mcp_access_token, row["session_id"], native_sandbox=True)
    return await sandbox_foundation._forward_mcp_request(request, token)


# Sandboxed data-apps authoring is confined to this prefix — the ticket's
# `data_apps` scope grants replay access to the data-apps control-plane API
# only, never the wider `/api/*` surface `agnes-api`/`agnes-mcp` expose.
#
# `/api/sharing/*` (owner-scoped Library/data-app sharing, incl. `agnes app
# share` / `data_app_share*` for the `data_app` resource type — TCRD-291) does
# NOT need adding here: it is not `require_admin`-gated, so a `main`- or
# `mcp`-scoped ticket already reaches it through the ordinary `agnes-api`/
# `agnes-mcp` replay above (`_route_requires_admin` only refuses admin
# mutations, and `/api/sharing/*` isn't one). Widening THIS prefix would be
# the wrong fix for a surface that was never narrowed in the first place.
_DATA_APPS_PATH_PREFIX = "/api/data-apps"


def _within_data_apps_prefix(path: str) -> bool:
    return path == _DATA_APPS_PATH_PREFIX or path.startswith(_DATA_APPS_PATH_PREFIX + "/")


def _ticket_owner_for_git(session_id: str) -> Dict[str, Any]:
    """The user a brokered git request runs as — solo sessions only.

    Deliberately narrower than `_mint_identity_jwt`. Pushing to an app's repo
    is a write with no notion of a partial identity, and an **agent session**
    runs under owner-grants ∩ agent-scope, and nothing in that intersection
    describes repository access.

    It fails closed with 403 rather than falling through to the owner. Solo sessions — what web chat actually uses — resolve to their
    owner.
    """
    session = chat_session_repo().get_session(session_id)
    if session is None:
        raise HTTPException(status_code=401, detail="ticket_session_not_found")
    from src.source_access.channel_reach import is_channel_session

    if is_channel_session(session):
        raise HTTPException(status_code=403, detail="git_not_available_to_channel_session")
    agent_id = getattr(session, "agent_id", None)
    if agent_id:
        agent = agents_repo().get_by_id(agent_id, include_managed=True)
        if agent is None or agent.get("deleted_at") is not None:
            raise HTTPException(status_code=401, detail="ticket_agent_not_found")
        if not agent_is_passthrough(agent):
            raise HTTPException(status_code=403, detail="git_not_available_to_scoped_agent")
    user = users_repo().get_by_email(session.user_email)
    if user is None:
        raise HTTPException(status_code=401, detail="ticket_user_not_found")
    return user


async def data_apps_git_broker(
    slug: str,
    path: str,
    request: Request,
    row: Dict[str, Any] = Depends(require_broker_ticket),
) -> Response:
    """Carry a sandbox's git traffic to a hosted app's repo.

    Without this the authoring flow has no transport at all. The sandbox
    reaches Agnes only through the in-sandbox relay — `runner.py` rewrites
    `AGNES_SERVER` to it so "the relay is the only thing that ever holds a
    real credential" — and the relay's `data_apps` ticket is confined by
    `_within_data_apps_prefix` to `/api/data-apps*`. A repo lives at
    `/data-apps.git/<slug>`, a different top-level prefix, so `git clone`
    from a sandbox was refused by the broker and (going direct) by the
    sandbox's own egress hook. Watched live: the agent fetched a credential,
    then failed to clone by name, by hostname and by IP.

    Unlike its `{method, path, body}` siblings this is a **proxy**, not an
    envelope replay: git speaks binary bodies and its own content types, and
    its first call is a GET. It is also the one broker route that attaches a
    credential rather than an identity JWT — the git surface authenticates
    only a `data-app-git:<slug>` PAT in basic auth (see
    `app/api/data_apps_git.py`). That token is minted per request and revoked
    in `finally`, so the sandbox never holds one and nothing outlives the
    call.

    Authorization is layered, not replaced: this route pins the slug to an app
    the session's user owns, admin or not, and the git surface then applies
    its own owner-or-admin check and its own scope-vs-slug pin. Bodies are buffered
    (an app repo is a scaffold, not a monorepo); a genuinely large push is a
    reason to revisit, not a reason to stream today.
    """
    _require_scope(row, "data_apps")
    if await asyncio.to_thread(exchange_guard.refuses_session, row.get("session_id")):
        raise HTTPException(status_code=403, detail=exchange_guard.REFUSAL_CODE)
    if await asyncio.to_thread(outside_text.session_id_is_outside_text, row.get("session_id")):
        raise HTTPException(status_code=403, detail=outside_text.REFUSAL_CODE)

    from app.api.data_apps import mint_git_token

    user = _ticket_owner_for_git(row["session_id"])
    app_row = data_apps_repo().get_by_slug(slug)
    if app_row is None:
        raise HTTPException(status_code=404, detail="data_app_not_found")
    if not (app_row.get("owner_user_id") == user["id"] or is_data_app_collaborator(user["id"], app_row)):
        try:
            audit_repo().log(
                action="broker_data_apps_git_rejected",
                params={"slug": slug, "session_id": row.get("session_id")},
                result="denied",
                client_kind="broker",
            )
        except Exception:
            pass
        raise HTTPException(status_code=403, detail="forbidden")

    # A DRAFT shares its parent's repository — `create_draft` never gives it
    # one of its own — so both the token's scope and the target path must name
    # the PARENT. Minted and aimed at the draft's own slug, the git surface
    # refuses the token (its scope pins the slug to the repo being requested)
    # and `repo_path(<draft_slug>)` has no HEAD to serve. That is the path the
    # data-apps skill actually walks: it tells the agent to work on a draft.
    # Ownership was already checked against `app_row` above — the parent is
    # the same owner by construction (`create_draft` copies `owner_user_id`).
    # (Devin Review on this PR.)
    repo_row = app_row
    if app_row.get("is_draft") and app_row.get("parent_app_id"):
        parent = data_apps_repo().get(app_row["parent_app_id"])
        if parent is None:
            raise HTTPException(status_code=404, detail="draft_parent_not_found")
        repo_row = parent
    repo_slug = repo_row["slug"]

    token_id, token = mint_git_token(repo_row)
    try:
        basic = base64.b64encode(f"agnes:{token}".encode()).decode()
        headers = {"Authorization": f"Basic {basic}"}
        ctype = request.headers.get("content-type")
        if ctype:
            headers["Content-Type"] = ctype
        # Modern git sends `Git-Protocol: version=2` on the initial
        # `info/refs` GET, and the git surface turns it into `GIT_PROTOCOL`
        # for `git http-backend`. Dropping it silently downgraded every
        # brokered clone and fetch to the v0 protocol — correct output, but
        # the whole ref advertisement on every call instead of the filtered
        # v2 one. Forwarded verbatim; the header carries no credential.
        # (Devin Review on this PR.)
        git_protocol = request.headers.get("git-protocol")
        if git_protocol:
            headers["Git-Protocol"] = git_protocol
        target = f"/data-apps.git/{repo_slug}/{path}"
        if request.url.query:
            target = f"{target}?{request.url.query}"
        body = await request.body()
        transport = httpx.ASGITransport(app=request.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://broker-replay") as client:
            upstream = await client.request(
                request.method,
                target,
                headers=headers,
                content=body,
                timeout=120.0,
            )
    finally:
        try:
            # DELETE, not revoke. This token lives for one git call and is
            # minted on every one of them — a clone is several — so revoking
            # left a permanent dead row per request in the owner's token list,
            # drowning the PATs they actually manage. Revocation is for a
            # credential someone might still hold; nobody ever held this one
            # but the broker, and it is dead before the response returns.
            # (Devin Review on this PR.)
            access_token_repo().delete(token_id)
        except Exception:
            logger.warning("could not delete per-request git token %s", token_id, exc_info=True)

    if request.method == "POST" and upstream.status_code == 200:
        try:
            from app.chat import data_app_edit_notes
            from app.marketplace_server.git_router import is_push_request

            if is_push_request(request, path):
                pushed = await asyncio.to_thread(data_app_edit_notes.landed_branches, repo_slug, body)
                await asyncio.to_thread(data_app_edit_notes.record_agent_push, row["session_id"], repo_slug, pushed)
        except Exception:
            logger.warning("draft heads not recorded after a push to %s", repo_slug, exc_info=True)

    return Response(
        content=upstream.content,
        status_code=upstream.status_code,
        media_type=upstream.headers.get("content-type"),
    )


# Registered as two distinct routes rather than one `methods=["GET", "POST"]`
# route so each verb gets its own `operation_id` — same rationale as
# `data_apps_git_get`/`data_apps_git_post` in app/api/data_apps_git.py, which
# FastAPI otherwise warns about as a duplicate operation id.
router.add_api_route(
    "/data-apps.git/{slug}/{path:path}",
    data_apps_git_broker,
    methods=["GET"],
    operation_id="broker_data_apps_git_get",
)
router.add_api_route(
    "/data-apps.git/{slug}/{path:path}",
    data_apps_git_broker,
    methods=["POST"],
    operation_id="broker_data_apps_git_post",
)


@router.post("/data-apps")
async def data_apps_broker(request: Request, row: Dict[str, Any] = Depends(require_broker_ticket)) -> Response:
    """Replay a sandboxed authoring agent's request under the ticket identity,
    confined to the `/api/data-apps` control-plane surface.

    Twin of `agnes-api`/`agnes-mcp`: same ticket-scope + in-process ASGI
    replay pattern, gated on the `data_apps` scope. The extra path-prefix
    check keeps a data_apps-scoped ticket from reaching any other `/api/*`
    route even though `_replay` itself would happily dispatch there (its own
    gate only blocks admin-mutation routes).

    The confinement check MUST decide on the same canonicalized path
    `_replay`/ASGITransport actually dispatches on — a raw-string
    ``.startswith()`` check on the agent-supplied path diverges from the
    real dispatch target exactly like the admin-route gate's pre-#849 bug:
    ``{"path": "/api/data-apps/../catalog"}`` passes a literal prefix check
    but resolves (via `_normalize_broker_path`, the same canonicalizer
    `_replay` uses) to `/api/catalog` — a real, non-admin, out-of-prefix
    route. So canonicalize FIRST, gate on the canonicalized path, and hand
    the SAME canonical path to `_replay` (never the raw agent-supplied
    string) so the gate and the dispatch cannot diverge.

    Beyond the prefix check, any canonicalized path that still contains a
    literal ``..`` segment is rejected outright — httpx's dot-segment
    collapse (which `_normalize_broker_path` relies on) only resolves
    *literal* ``..`` at URL-construction time; a percent-encoded segment
    (``%2e%2e``, ``..%2f``) survives decoding as a literal ``..`` string
    that still starts with ``/api/data-apps/`` without being collapsed. No
    legitimate `/api/data-apps/*` call ever needs a `..` segment, so this is
    pure defense-in-depth against relying on "it happens to 404".
    """
    _require_scope(row, "data_apps")
    if await asyncio.to_thread(exchange_guard.refuses_session, row.get("session_id")):
        raise HTTPException(status_code=403, detail=exchange_guard.REFUSAL_CODE)
    if await asyncio.to_thread(outside_text.session_id_is_outside_text, row.get("session_id")):
        raise HTTPException(status_code=403, detail=outside_text.REFUSAL_CODE)
    body = await request.json()
    raw_path = body.get("path")

    try:
        target = _normalize_broker_path(raw_path)
    except HTTPException:
        try:
            audit_repo().log(
                action="broker_data_apps_path_rejected",
                params={"raw_path": str(raw_path)[:200], "session_id": row.get("session_id")},
                result="denied",
                client_kind="broker",
            )
        except Exception:
            pass
        raise

    norm_path = target.path
    has_dot_segment = ".." in norm_path.split("/") or "." in norm_path.split("/")
    if has_dot_segment or not _within_data_apps_prefix(norm_path):
        try:
            audit_repo().log(
                action="broker_data_apps_path_rejected",
                params={
                    "raw_path": str(raw_path)[:200],
                    "normalized_path": norm_path,
                    "session_id": row.get("session_id"),
                },
                result="denied",
                client_kind="broker",
            )
        except Exception:
            pass
        raise HTTPException(status_code=403, detail="path_not_allowed")

    # Hand `_replay` the SAME canonical path+query just validated — never the
    # raw agent-supplied string — so its own (idempotent) re-normalization
    # cannot land anywhere but here.
    canonical = norm_path
    if target.query:
        canonical = f"{norm_path}?{target.query.decode('ascii')}"
    body = {**body, "path": canonical}

    resp = await _replay(request, row, body)
    return _to_response(resp)


def _completion_request_hints(raw_body: bytes, vertex_target: Any) -> "tuple[Optional[str], bool]":
    """``(model, stream)`` as the request declares them — the model from the
    Vertex path when the call is a native Vertex invocation, else from the
    Messages body. Never raises: a malformed body is the upstream's 400."""
    model: Optional[str] = getattr(vertex_target, "model", None) if vertex_target is not None else None
    stream = False
    try:
        parsed = json.loads(raw_body)
        if isinstance(parsed, dict):
            model = model or (str(parsed["model"]) if parsed.get("model") else None)
            stream = bool(parsed.get("stream"))
    except (ValueError, TypeError):
        pass
    return model, stream


def _turn_for_row(row: Dict[str, Any], *, started_at: datetime) -> Optional[TurnRecord]:
    """The live chat turn for the ticket's session, if one was published.

    ``None`` when the ticket carries no session, when no turn is in flight,
    when the coordination backend cannot say, and when the record IS there
    but its own turn started AFTER ``started_at`` — a completion whose turn
    is unknown, or whose only candidate record cannot possibly be the turn
    that caused it (another turn landing mid-completion, see the
    module notes on overlap), is a root span with a null ``turn_id``, never
    a failed forward, and never a wrong attribution (spec 3.2, finding A).
    """
    try:
        session_id = row.get("session_id")
        if not session_id:
            return None
        turn = read_turn(session_id)
        if turn is None:
            return None
        if not started_no_later_than(turn, started_at):
            logger.debug(
                "broker: turn %s for session %s started after this completion began; not attributing",
                turn.turn_id,
                session_id,
            )
            return None
        return turn
    except Exception:  # noqa: BLE001 - a measurement never costs a forward
        logger.debug("broker: could not read the turn record", exc_info=True)
        return None


def _completion_context(
    row: Dict[str, Any],
    *,
    agent_row: Optional[Dict[str, Any]],
    caller_user_id: Optional[str],
    turn: Optional[TurnRecord] = None,
    job_id: str | None = None,
) -> LlmCallContext:
    """The labels for one brokered completion: what work it is, whose it is.

    Everything the broker knows first-hand from the ticket it just
    validated — no session read, no email. The identity is the resolved
    user id (never the address, spec 3.6) and the bound agent's id when
    there is one; an agent-less session is labelled all the same, because a
    call nobody can attribute is exactly the one a cost report must not
    lose.

    ``turn`` is the chat turn that caused the call (``_turn_for_row``). It
    supplies what the ticket cannot: which turn this is, whether the
    session is agent-API or chat work, and — only where the ticket has
    nothing of its own — the user and agent ChatManager resolved when the
    turn opened. The ticket's own resolution always wins: it is first-hand,
    and the turn record may be one turn stale.
    """
    return LlmCallContext(
        workload=turn.workload if turn else "chat",
        purpose=turn.purpose if turn and turn.purpose else "completion",
        session_id=row.get("session_id"),
        turn_id=turn.turn_id if turn else None,
        user_id=caller_user_id or (turn.user_id if turn else None),
        agent_id=(agent_row.get("id") if agent_row else (turn.agent_id if turn else None)),
        job_id=job_id,
    )


#: Upper bound on the provider's own error name. A classification is a short
#: token (`invalid_request_error`, `overloaded_error`); anything longer is not
#: one, and the ledger column is not a place to discover that at read time.
_MAX_ERROR_TYPE_LEN = 64

#: The shape of a classification: one lowercase snake_case token, the way the
#: Messages API names its error types. Anything else — a sentence, a quoted
#: prompt fragment, a model name with dots and dashes — is NOT a class, and
#: is refused rather than trimmed to length: this row lands whether or not
#: content export is on, so nothing that could be the request's own text may
#: reach it, not even the first 64 characters of it.
_ERROR_TYPE_TOKEN = re.compile(r"^[a-z][a-z0-9_]{0,%d}$" % (_MAX_ERROR_TYPE_LEN - 1))


def _upstream_error_envelope(body: bytes | None) -> dict[str, Any] | None:
    if not body:
        return None
    try:
        parsed = json.loads(body)
    except (ValueError, TypeError, RecursionError):
        return None
    if not isinstance(parsed, dict):
        return None
    error = parsed.get("error")
    return error if isinstance(error, dict) else None


def _upstream_error_type(body: Optional[bytes]) -> Optional[str]:
    """The provider's own name for why it refused, or ``None``.

    A 4xx/5xx from the Messages API answers
    ``{"error": {"type": "invalid_request_error", "message": ...}}``. Only
    ``type`` is read, and only when it has the SHAPE of a classification
    (``_ERROR_TYPE_TOKEN``). ``message`` quotes the request back — a prompt
    length, a model name, sometimes the content itself — and this row is
    written for every instance regardless of whether content export is on,
    so it has no business here; nor does a ``type`` that carries prose, which
    an upstream we do not control could just as well send.

    Returns ``None`` for anything that is not that envelope (an HTML page from
    a proxy, an empty body, a truncated stream mirror) or not that shape. The
    caller falls back to the status code, which is what every error row
    carried before.
    """
    error = _upstream_error_envelope(body)
    if error is None:
        return None
    name = error.get("type")
    if not isinstance(name, str):
        return None
    name = name.strip()
    return name if _ERROR_TYPE_TOKEN.fullmatch(name) else None


def _upstream_error_reason(body: bytes | None, status_code: int | None, error_type: str | None) -> str:
    error = _upstream_error_envelope(body)
    message = error.get("message") if error is not None else None
    return classify_error_reason(
        message if isinstance(message, str) else None, http_status=status_code, error_type=error_type
    )


_LOGGABLE_MODEL = re.compile(r"[A-Za-z0-9._@:/-]{1,128}")


def _loggable_model(value: Any) -> str:
    return value if isinstance(value, str) and _LOGGABLE_MODEL.fullmatch(value) else "unknown"


_STREAM_ENDED_BY_ERROR_TYPE = {
    "client": "stream_client_disconnect",
    "upstream": "stream_upstream_ended",
}


def _record_completion(
    *,
    context: LlmCallContext,
    span: Any,
    upstream: str,
    model_requested: Optional[str],
    usage: Optional[Dict[str, Any]],
    status_code: Optional[int],
    latency_ms: Optional[int],
    summary: "_otel.CompletionSummary",
    error: Optional[BaseException] = None,
    response_truncated: bool = False,
    upstream_error_type: Optional[str] = None,
    upstream_error_reason: str | None = None,
    stream_ended_by: Optional[str] = None,
    bytes_forwarded: Optional[int] = None,
    call_id: str | None = None,
    provider: str | None = None,
    external_rates: bool = False,
) -> Optional[LlmCallRecord]:
    """Build, price and buffer the ``llm_calls`` row for one completion.

    Runs for EVERY completion — export on or off, agent-bound or not, and
    for a failure too (a zero-cost error row, never a gap in the ledger).
    The span's ids go on the row when a span was opened, so the row and the
    exported span describe the same call. Returns the record so the caller
    can finish the span with the price it just computed; returns ``None``
    if anything went wrong, because a measurement never costs a forward.
    ``response_truncated`` marks a streamed completion whose usage was
    recovered from the head/tail edges after the full-body mirror
    overflowed — the tokens and price are still real (spec 3.1).
    """
    try:
        provider = provider or ("gcp.vertex_ai" if upstream == "vertex" else "anthropic")
        trace_id, span_id = _otel.span_ids(span) if span is not None else (None, None)
        stream_error_type = summary.stream_error_type
        failed = error is not None or (status_code is not None and status_code >= 400) or stream_error_type is not None
        # A STREAM that never reached a stop reason -- the client walked
        # away, the upstream cut the connection mid-answer -- returned a
        # perfectly good HTTP 200, so a status derived from the status code
        # alone would file a half-delivered answer under "ok" and quietly
        # flatter every error and quality summary built on this ledger.
        # It gets its own status instead. `stream_complete` is None for a
        # non-streaming call (only `text/event-stream` sets it), so nothing
        # but a real interrupted stream can land here.
        incomplete = not failed and summary.stream_complete is False
        incomplete_error_type = _STREAM_ENDED_BY_ERROR_TYPE.get(stream_ended_by, "stream_incomplete")
        if stream_error_type is not None or incomplete:
            logger.warning(
                "broker: streamed completion cut (provider=%s, model=%s, bytes_forwarded=%s, "
                "classification=%s, upstream_error_type=%s, upstream_error_message=%r)",
                provider,
                _loggable_model((usage or {}).get("model") or summary.model or model_requested),
                bytes_forwarded,
                incomplete_error_type,
                stream_error_type,
                summary.stream_error_message if _otel.capture_content_enabled("chat") else None,
            )
        if status_code == 200 and not usage:
            # A 200 from the Messages API always carries usage, so "none
            # parsed" means the body did not read as one — and the row below
            # is about to report a real, billed call as costing nothing.
            # That silence is how the Brotli forward above stayed invisible:
            # the ledger looked complete, it was just wrong.
            logger.warning(
                "broker: 200 completion with no readable usage (session %s, upstream %s) — "
                "recording a zero-cost row; the response body did not parse",
                context.session_id,
                upstream,
            )
        record = build_record(
            call_id=call_id,
            kind="completion",
            context=context,
            provider=provider,
            upstream=upstream,
            model_requested=model_requested,
            model_response=(usage or {}).get("model") or summary.model,
            usage=usage,
            latency_ms=latency_ms,
            status=("error" if failed else "incomplete" if incomplete else "ok"),
            error_type=(
                type(error).__name__
                if error is not None
                # The provider already said why, in the body it just sent
                # (`upstream_error_type`, read once at the call site and
                # shared with the span). Repeating the status code here
                # made every refusal look alike: 154 rows on one instance
                # all reading `400`, with the reason discarded.
                else (
                    (upstream_error_type or stream_error_type or str(status_code))
                    if failed
                    else (incomplete_error_type if incomplete else None)
                )
            ),
            http_status=status_code,
            error_reason=(
                upstream_error_reason
                or classify_error_reason(
                    None, http_status=status_code, error_type=upstream_error_type or stream_error_type
                )
                if failed
                else None
            ),
            prompt_chars=summary.prompt_chars,
            completion_chars=summary.completion_chars,
            stop_reason=summary.stop_reason,
            stream_complete=summary.stream_complete,
            response_truncated=response_truncated,
            trace_id=trace_id,
            span_id=span_id,
            external_rates=external_rates,
        )
        usage_accumulator.add_call(record.to_row())
        return record
    except Exception:  # noqa: BLE001 - a measurement never costs a forward
        logger.debug("broker: could not record the completion", exc_info=True)
        return None


async def _start_otel_completion_span(
    *,
    row: Dict[str, Any],
    raw_body: bytes,
    vertex_target: Any,
    upstream: str,
    context: LlmCallContext,
    parent_context: Any = None,
) -> Any:
    """Open the broker's completion span, labelled by the call context the
    caller already built. No session read on this path: identity comes from
    the ticket's own resolution, so tracing costs no extra query — and never
    the user's email, which is personal data with no join value off-instance
    (spec 3.6). ``parent_context`` is the chat turn's span when one is known."""
    model, stream = _completion_request_hints(raw_body, vertex_target)
    return _otel.start_completion_span(
        upstream=upstream,
        model=model,
        stream=stream,
        session_id=row.get("session_id"),
        ticket_scope=row.get("scope"),
        user_id=context.user_id,
        agent_id=context.agent_id,
        context=context,
        parent_context=parent_context,
    )


#: The three OTLP/HTTP signal paths an SDK exports to. Exact allowlist — the
#: relay forwards whatever path the sandbox names, so anything else is refused
#: here and never resolved against the collector.
_OTLP_SIGNALS = frozenset({"traces", "metrics", "logs"})
#: One OTLP export batch is bounded by the SDK's batch processor (hundreds of
#: KiB at the very most); anything past this is not telemetry.
_OTLP_MAX_BODY_BYTES = 8 * 1024 * 1024
_OTLP_TIMEOUT = httpx.Timeout(connect=10.0, read=30.0, write=30.0, pool=10.0)
#: Inbound headers worth forwarding: the wire format and its compression. The
#: relay already dropped the credential/hop-by-hop sets; everything else is
#: the sandbox's business, not the collector's. ``content-encoding`` survives
#: only when the batch is forwarded as received — a batch the content policy
#: decoded and re-serialised leaves here uncompressed, and says so.
_OTLP_FORWARDED_REQUEST_HEADERS = frozenset({"content-type", "content-encoding"})


_otlp_collector = _otel.collector
_parse_otlp_headers = _otel.parse_otlp_headers


def _empty_otlp_success(signal: str) -> Response:
    return Response(content=empty_export_response(signal), status_code=200, media_type="application/x-protobuf")


@router.post("/otlp/v1/{signal}", name="otlp_proxy")
async def otlp_proxy(signal: str, request: Request, row: Dict[str, Any] = Depends(require_broker_ticket)) -> Response:
    """Forward one OTLP/HTTP export batch from the engine's sandbox to the
    instance's collector, credential injected server-side.

    Accepts ONLY the ``kai_otlp`` scope — the ticket ``/api/kai/tickets`` mints
    for the relay's ``otlp`` scope on every turn; an ``llm``/``main`` ticket
    is refused with the usual scope-mismatch audit. The collector is the
    instance's own (``observability.otlp.endpoint`` with the ``otlp/headers``
    vault row), reached only through the SSRF-safe client with no redirects:
    https to a public address, unless the deployment pins the endpoint with
    ``AGNES_CONFIG_ENDPOINT_LOCKS``, which also admits a private network
    address (plain http only to one). Without one — the endpoint unset, unreadable or
    refused, or the vault row unreadable or not a safe header set — the
    batch is accepted and dropped: ``200`` with the signal's empty OTLP
    success response, nothing sent upstream, and the route logs nothing for
    it. Export off is a runtime setting, and the engine's turn must never
    fail on it.

    The body is the SDK's protobuf batch. It is forwarded under the
    instance's content-export policy (``observability.content_export`` —
    :mod:`src.observability.content_policy`), the same record the broker's
    own completion spans obey, because the sandbox's spans carry the prompt
    and the answer in their attributes:

    - ``full`` — forwarded byte-for-byte with its compression header.
    - ``pseudonymized`` — traces and log bodies rewritten through the
      instance anonymizer; the batch is re-serialized uncompressed.
    - ``off`` (the default) — the content attributes are stripped from
      traces (the structural turn/step/tool spans still flow) and a logs
      batch is accepted and dropped, so the exporter sees a 2xx rather than
      retrying a decision the operator made.

    Metrics carry counts, never content, and are always forwarded as sent.

    **The relay fails closed on content:** under ``off`` / ``pseudonymized``
    a batch it cannot decode is refused with ``400 otlp_batch_undecodable``,
    never forwarded unstripped — a relay that cannot read a batch cannot
    claim the batch is free of content.

    The collector's 2xx body comes back as-is (the OTLP success response),
    its error text never does — the status (and ``Retry-After``, which the
    exporter's retry honours) is enough.
    """
    _require_scope(row, "kai_otlp")
    if signal not in _OTLP_SIGNALS:
        raise HTTPException(status_code=404, detail={"code": "otlp_signal_not_supported"})
    collector = _otlp_collector()
    if collector is None:
        return _empty_otlp_success(signal)
    base, operator_headers = collector.endpoint, dict(collector.headers)
    # Refuse a declared-oversized batch before buffering it; the post-read
    # check below still catches an undeclared or lying length.
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > _OTLP_MAX_BODY_BYTES:
        raise HTTPException(status_code=413, detail={"code": "otlp_batch_too_large"})
    body = await request.body()
    if len(body) > _OTLP_MAX_BODY_BYTES:
        raise HTTPException(status_code=413, detail={"code": "otlp_batch_too_large"})

    # The relay is workload `chat` by definition (spec 3.6): the engine's
    # sandbox exports one turn's own spans, so its content obeys the same
    # `chat` allowlist entry as the broker's own completion spans, never a
    # different one.
    mode = _content_policy.content_export_mode(workload="chat")
    if mode != "off" and _otel.session_content_withheld(row.get("session_id")):
        mode = "off"
    encoding: Optional[str] = request.headers.get("content-encoding")
    try:
        if signal == "traces" and mode != "full":
            body = scrub_traces(body, mode=mode, content_encoding=encoding)
            encoding = None
        elif signal == "logs" and mode != "full":
            if mode == "off":
                return _empty_otlp_success(signal)
            body = scrub_logs(body, mode=mode, content_encoding=encoding) or b""
            encoding = None
    except OtlpBatchUndecodable as exc:
        logger.warning("broker: refused an undecodable %s batch under content mode %s", signal, mode)
        raise HTTPException(status_code=400, detail={"code": "otlp_batch_undecodable"}) from exc

    headers = {k: v for k, v in request.headers.items() if k.lower() in _OTLP_FORWARDED_REQUEST_HEADERS}
    headers.setdefault("content-type", "application/x-protobuf")
    if encoding is None:
        # The batch was decoded and re-serialised — whatever the sandbox
        # compressed, what leaves here is plain protobuf.
        headers = {k: v for k, v in headers.items() if k.lower() != "content-encoding"}
    headers.update(operator_headers)
    client_cm = ssrf_safe_client.build_async_client(
        timeout=_OTLP_TIMEOUT, follow_redirects=False, **collector.guard_options()
    )
    try:
        async with client_cm as client:
            upstream = await client.post(f"{base}/v1/{signal}", content=body, headers=headers)
    except ssrf_safe_client.SSRFRejected as exc:
        logger.warning("broker: the egress guard refused the OTLP collector for a %s batch: %s", signal, exc.reason)
        raise HTTPException(status_code=502, detail={"code": "otlp_collector_refused"}) from exc
    except httpx.HTTPError as exc:
        # The collector's hostname/credential is operator config; the sandbox
        # gets a typed 502 and the operator gets the class of failure.
        logger.warning("broker: OTLP collector unreachable for %s batch: %s", signal, type(exc).__name__)
        raise HTTPException(status_code=502, detail={"code": "otlp_collector_unreachable"}) from exc
    passthrough: Dict[str, str] = {}
    retry_after = upstream.headers.get("retry-after")
    if retry_after:
        passthrough["retry-after"] = retry_after
    if 200 <= upstream.status_code < 300:
        return Response(
            content=upstream.content,
            status_code=upstream.status_code,
            media_type=upstream.headers.get("content-type"),
            headers=passthrough or None,
        )
    logger.warning("broker: OTLP collector answered %s for a %s batch", upstream.status_code, signal)
    return Response(status_code=upstream.status_code, headers=passthrough or None)


async def _routing_authority(request: Request, raw_body: bytes, chat_cfg: Any) -> tuple[dict, dict | None, str | None]:
    fresh_row = await asyncio.to_thread(require_broker_ticket, request)
    fresh_row.pop("_session", None)
    agent, caller = await asyncio.to_thread(_agent_and_caller_for_ticket, fresh_row, None)
    if agent is not None:
        utilities = getattr(chat_cfg, "agent_api_utility_models", []) or []
        if check_model(raw_body, agent, utilities):
            raise HTTPException(status_code=403, detail={"code": "model_not_allowed"})
        total = (
            await asyncio.to_thread(
                cached_month_total, agent["id"], getattr(chat_cfg, "agent_api_budget_cache_ttl_s", 60)
            )
            if agent.get("token_budget_monthly") is not None
            else None
        )
        error = check_budget(agent, total) if total is not None else None
        run_state = await asyncio.to_thread(run_budget_state, agent["id"], fresh_row.get("session_id"), None)
        error = error or check_run_budget(run_state)
        if error:
            await asyncio.to_thread(mark_budget_refused, fresh_row.get("session_id"), error)
            raise HTTPException(
                status_code=429,
                detail={"code": error},
                headers={"x-should-retry": "false", "x-agnes-budget-refusal": error},
            )
    return fresh_row, agent, caller


async def _agent_policy_gate(
    row: Dict[str, Any],
    agent_row: Dict[str, Any],
    session: Any,
    chat_cfg: Any,
    model_error: Optional[str],
) -> tuple[Dict[str, str], Optional[tuple[float, float]]]:
    budget_ttl_s = getattr(chat_cfg, "agent_api_budget_cache_ttl_s", 60)
    budget = agent_row.get("token_budget_monthly")
    month_total: Optional[int] = None
    budget_headers: Dict[str, str] = {}
    if budget is not None:
        month_total = await asyncio.to_thread(cached_month_total, agent_row["id"], budget_ttl_s)
        budget_headers = {
            "x-agnes-budget-limit": str(budget),
            "x-agnes-budget-used": str(month_total),
        }
    if model_error:
        raise HTTPException(status_code=403, detail={"code": model_error}, headers=budget_headers or None)
    if month_total is not None:
        budget_err = check_budget(agent_row, month_total)
        if budget_err:
            await asyncio.to_thread(mark_budget_refused, row.get("session_id"), budget_err)
            raise HTTPException(
                status_code=429,
                detail={"code": budget_err},
                headers={**budget_headers, "x-should-retry": "false", "x-agnes-budget-refusal": budget_err},
            )
    run_state = await asyncio.to_thread(run_budget_state, agent_row["id"], row.get("session_id"), session)
    run_err = check_run_budget(run_state)
    if run_err:
        budget_limit, spent = run_state  # type: ignore[misc]
        await asyncio.to_thread(mark_budget_refused, row.get("session_id"), run_err)
        raise HTTPException(
            status_code=429,
            detail={"code": run_err},
            headers={
                **budget_headers,
                "x-should-retry": "false",
                "x-agnes-budget-refusal": run_err,
                "x-agnes-run-budget-usd": f"{budget_limit:.4f}",
                "x-agnes-run-spent-usd": f"{spent:.4f}",
            },
        )
    return budget_headers, run_state


_COUNT_TIMEOUT_S = 5.0
_COUNT_DROPPED_HEADERS = frozenset(
    {"accept", "accept-encoding", "connection", "content-length", "content-type", "host", "transfer-encoding"}
)


def _count_request(
    body: bytes, model: Optional[str], *, upstream_base: str, vertex_mode: bool, chat_cfg: Any
) -> Optional[tuple[str, bytes]]:
    try:
        payload = json.loads(body)
    except (TypeError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    counted = count_payload(payload, model)
    if not counted.get("model"):
        return None
    raw = json.dumps(counted, ensure_ascii=False).encode()
    if not vertex_mode:
        return f"{upstream_base}/v1/messages/count_tokens", raw
    try:
        path, vertex_body = count_tokens_to_vertex(
            raw, getattr(chat_cfg, "vertex_project_id", ""), getattr(chat_cfg, "vertex_region", "")
        )
    except ValueError:
        return None
    return f"{upstream_base}{path}", vertex_body


async def _count_input_tokens(
    client: httpx.AsyncClient, target: Optional[tuple[str, bytes]], headers: Dict[str, str]
) -> Optional[int]:
    if target is None:
        return None
    url, body = target
    sent = {k: v for k, v in headers.items() if k.lower() not in _COUNT_DROPPED_HEADERS}
    sent["content-type"] = "application/json"
    try:
        resp = await client.request("POST", url, content=body, headers=sent, timeout=_COUNT_TIMEOUT_S)
        tokens = resp.json().get("input_tokens") if resp.status_code == 200 else None
    except Exception:
        logger.warning("broker: counting the input of a budgeted call failed; capping by its size", exc_info=True)
        return None
    if isinstance(tokens, int) and not isinstance(tokens, bool) and tokens >= 0:
        return tokens
    logger.warning("broker: no token count for a budgeted call (HTTP %s); capping by its size", resp.status_code)
    return None


def _budget_refusal(row: Dict[str, Any], run_state: tuple[float, float]) -> HTTPException:
    budget_limit, spent = run_state
    mark_budget_refused(row.get("session_id"), AnswerUnaffordable.code)
    return HTTPException(
        status_code=429,
        detail={"code": AnswerUnaffordable.code},
        headers={
            "x-should-retry": "false",
            "x-agnes-budget-refusal": AnswerUnaffordable.code,
            "x-agnes-run-budget-usd": f"{budget_limit:.4f}",
            "x-agnes-run-spent-usd": f"{spent:.4f}",
        },
    )


async def _capped_to_run_budget(
    row: Dict[str, Any],
    body: bytes,
    run_state: Optional[tuple[float, float]],
    model: Optional[str],
    wire: str = MESSAGES_WIRE,
    *,
    external_rates: bool = False,
    count: Optional[Callable[[], Awaitable[Optional[int]]]] = None,
) -> CappedBody:
    if run_state is None:
        return CappedBody(body, None)
    warm = await asyncio.to_thread(cached_prefix_tokens, row.get("session_id"), model) if wire == MESSAGES_WIRE else 0

    def capped(tokens: Optional[int]) -> CappedBody:
        return cap_body(
            body, run_state, model, wire, external_rates=external_rates, input_tokens=tokens, warm_tokens=warm
        )

    try:
        by_size = await asyncio.to_thread(capped, None)
        if by_size.max_tokens is None or count is None:
            return by_size
    except AnswerUnaffordable:
        if count is None:
            raise await asyncio.to_thread(_budget_refusal, row, run_state) from None
        by_size = None
    exact = await count()
    if exact is None and by_size is not None:
        return by_size
    try:
        return await asyncio.to_thread(capped, exact)
    except AnswerUnaffordable:
        raise await asyncio.to_thread(_budget_refusal, row, run_state) from None


async def _note_capped_stop(
    context: Optional[LlmCallContext],
    capped: Optional[int],
    stop_reason: Optional[str],
    *,
    run_state: Optional[tuple[float, float]] = None,
    model: Optional[str] = None,
    usage: Optional[Dict[str, Any]] = None,
) -> None:
    if context is None:
        return
    if capped is not None and stop_reason == "max_tokens":
        await asyncio.to_thread(record_budget_stop, context.session_id, BUDGET_STOP_CAPPED)
    if run_state is not None and usage:
        await asyncio.to_thread(record_cache_prefix, context.session_id, model, usage)


@router.post("/anthropic", name="anthropic_proxy_bare")
@router.post("/anthropic/{subpath:path}", name="anthropic_proxy_subpath")
async def anthropic_proxy(request: Request, row: Dict[str, Any] = Depends(require_broker_ticket)) -> Response:
    """Inject the real Anthropic API key server-side and forward to the
    pinned Anthropic API — the sandbox's dummy key is discarded, and the
    target host is never taken from the agent-supplied request.

    Registered for both the bare path and any sub-path: the Anthropic SDK
    appends ``/v1/messages`` (etc.) to its base URL, so the real request
    arrives at ``/api/broker/anthropic/v1/messages``. The sub-path is
    recomputed from ``request.url.path`` and forwarded to the pinned host —
    the agent-supplied request still cannot choose the target host (Devin
    review on #849). When LLM_DISPATCHER_URL is set, POST /v1/messages is
    instead forwarded to that dispatcher with LLM_DISPATCHER_API_KEY
    (token-arbitrage PoC); all other subpaths keep the pinned Anthropic
    upstream.

    Accepts `llm` alongside `main`: the embedded turn engine's egress ticket
    (`app/api/kai.py`) is minted in that narrower scope precisely so it cannot
    also authenticate `agnes-api`, which requires `main` and replays the whole
    non-admin `/api/*` surface. Found by Devin Review on #1235."""
    return await _anthropic_forward(request, row, upstream_path=request.url.path[len("/api/broker/anthropic") :] or "/")


async def _anthropic_forward(request: Request, row: dict[str, Any], *, upstream_path: str) -> Response:
    from app.chat.copilot_gateway_authority import GATEWAY_PROTOCOL_VERSION, GATEWAY_REF_PREFIX
    from app.chat.copilot_policy import FAST_CONVERSATION_PROTOCOL_VERSION, FAST_CONVERSATION_SCOPE

    _require_scope(row, "main", "llm", FAST_CONVERSATION_SCOPE)
    fast_conversation = row.get("scope") == FAST_CONVERSATION_SCOPE
    broker_origin_ns = monotonic_ns()
    broker_points = []
    if fast_conversation:
        dependency = getattr(request.state, "copilot_broker_dependency_timing", None)
        if isinstance(dependency, tuple) and len(dependency) == 2:
            broker_origin_ns = dependency[0]
            broker_points.append(("ticket_verified", dependency[1]))

    def mark_broker(stage: str) -> None:
        if fast_conversation and len(broker_points) < 48:
            broker_points.append((stage, monotonic_ns()))

    mark_broker("route_entry")
    if "_broker_native_session" in row:
        model_session = row["_broker_native_session"]
    else:
        model_session = await asyncio.to_thread(chat_session_repo().get_session, row.get("session_id"))
    model_reference = getattr(model_session, "sandbox_id", None)
    if getattr(model_session, "relay_protocol_version", None) == GATEWAY_PROTOCOL_VERSION or (
        isinstance(model_reference, str) and model_reference.startswith(GATEWAY_REF_PREFIX)
    ):
        await asyncio.to_thread(_deny_gateway_ticket_scope, row, expected_gateway=True)
    if model_session is not None and model_session.relay_protocol_version == 0:
        raise HTTPException(status_code=403, detail={"code": "copilot_model_contract_pending"})
    if fast_conversation != (
        model_session is not None and model_session.relay_protocol_version == FAST_CONVERSATION_PROTOCOL_VERSION
    ):
        raise HTTPException(status_code=403, detail={"code": "copilot_model_scope_mismatch"})
    # An `llm` ticket belongs to the embedded kai-agent engine, and its
    # authority is bounded by the session ROW, not only by its own TTL. This
    # route is the one place an already-issued egress ticket can still spend the
    # instance's LLM budget, and nothing else on the path checks the row:
    # `_require_session_credential` gates `/api/kai/*`, so it stops a deleted
    # conversation from minting NEW tickets while leaving an outstanding one
    # spendable.
    #
    # `app/api/kai.py` used to justify that gap by pointing at the scope-blind
    # `revoke_session` sweep that `ChatManager.kill` runs on permanent delete.
    # That sweep is conditional: `_kill_quietly` returns early when
    # `app.state.chat_manager is None`, which is the NORMAL state for an
    # instance that embeds the engine without running Agnes's own sandbox chat
    # (six branches in `app/main.py` set it, `chat.enabled` false among them).
    # On exactly the deployment this integration targets, nothing revoked the
    # ticket at all. Checked here instead — the fix that module already named as
    # the honest one.
    #
    # Narrowed to `llm` on purpose: `main` is the native relay's scope and its
    # traffic is the busy path, so it keeps paying nothing. Offloaded because a
    # synchronous DB read must not run on the event loop.
    # Found by Devin Review on this PR.
    llm_scope_session = None
    if row.get("scope") == "llm":
        llm_scope_session = model_session
        if llm_scope_session is None:
            raise HTTPException(status_code=401, detail="ticket_session_gone")
    try:
        raw_body = await request.body()
    except ClientDisconnect:
        return Response(status_code=499)
    mark_broker("body_received")
    from src.llm_vertex_labels import is_label_header

    headers = {
        k: v
        for k, v in request.headers.items()
        if not is_label_header(k)
        and k.lower()
        not in (
            "host",
            "authorization",
            "content-length",
            "accept-encoding",
            "x-api-key",
            "x-agnes-copilot-tier",
            "x-agnes-copilot-reason",
            "x-agnes-copilot-context",
            "x-agnes-gateway-turn",
        )
    }
    # Two halves, exactly as the MCP relay spells them out (`app/api/kai.py`):
    # this forward never sends `content-encoding` downstream (only
    # `_FORWARDED_RESPONSE_HEADERS` survive), so what it hands the sandbox has
    # to be DECODED — and dropping the sandbox's own `accept-encoding` alone is
    # a trap, because `build_request` re-adds httpx's default. Ask for
    # `identity` so nothing between here and the provider compresses at all.
    #
    # The in-sandbox SDK asks for `br, gzip, deflate`, and this proxy used to
    # forward that verbatim while httpx (no `brotli` installed, so its decoder
    # table is gzip/deflate only) left the Brotli body untouched. Every
    # NON-streaming completion therefore arrived as opaque bytes: the sandbox
    # got a body it could not read, and `parse_usage` could not read it either
    # — so a real, billed call landed in `llm_calls` as 0 tokens / $0.00, and
    # its tokens never reached the turn counters or an agent's monthly budget.
    # Streamed completions were never affected (SSE comes back uncompressed),
    # which is precisely why a turn showed two honest rows and eight blind ones.
    headers["Accept-Encoding"] = "identity"

    # Normalized ONCE and reused for both the policy gate below and the
    # `use_dispatcher` check further down — two independent `== "/v1/messages"`
    # comparisons against a `{subpath:path}` wildcard is exactly how they'd
    # diverge for a trailing/duplicate-slash variant (see
    # `_normalize_upstream_path`'s docstring).
    normalized_upstream_path = _normalize_upstream_path(upstream_path)
    if normalized_upstream_path == "/v1/messages/batches" or normalized_upstream_path.startswith(
        "/v1/messages/batches/"
    ):
        raise HTTPException(status_code=403, detail={"code": "anthropic_batch_unsupported"})
    is_messages_post = request.method == "POST" and normalized_upstream_path == "/v1/messages"
    is_count_tokens_post = request.method == "POST" and normalized_upstream_path == "/v1/messages/count_tokens"

    from app.chat.copilot_policy import copilot_enabled, current_routing_policy
    from app.chat.copilot_routing import (
        REASON_HEADER,
        TIER_HEADER,
        RoutedRequestBody,
        prepare_attempt_async,
        record_model_response,
        release_attempt,
        select_body,
        select_fast_body,
    )
    from app.chat.types import COPILOT_ROUTING_PROTOCOL_VERSION

    prepare_routed_attempt = prepare_attempt_async
    background_worker = None
    if model_session is None or (
        model_session.relay_protocol_version == COPILOT_ROUTING_PROTOCOL_VERSION
        and getattr(model_session.surface, "value", model_session.surface) == "api"
    ):
        from app.chat.copilot_background_runs import worker_binding

        background_worker = await asyncio.to_thread(worker_binding, row.get("session_id"))

    routing_tier = request.headers.get(TIER_HEADER)
    routing_reason = request.headers.get(REASON_HEADER)
    if fast_conversation and (not is_messages_post or routing_tier is not None or routing_reason is not None):
        raise HTTPException(status_code=403, detail={"code": "copilot_fast_request_invalid"})
    from app.chat.llm_main import live_config

    chat_cfg = await asyncio.to_thread(live_config, getattr(request.app.state, "chat_config", None))
    # Vertex mode (chat.llm.provider: vertex): the sandbox CLI runs in native
    # Vertex gateway mode and sends Vertex-shaped model paths; Messages-format
    # clients (the kai-agent engine) keep sending /v1/messages and get
    # rewritten below. Unlike anthropic mode's open forward, vertex mode is
    # FAIL CLOSED on subpaths: anything that is neither a valid Vertex model
    # invocation nor a known Messages endpoint is refused, never forwarded.
    vertex_mode = getattr(chat_cfg, "llm_provider", "anthropic") == "vertex"
    gateway_mode = getattr(chat_cfg, "llm_provider", "anthropic") == "gateway"
    vertex_target = parse_vertex_path(normalized_upstream_path) if vertex_mode else None
    if request.method == "POST":
        if model_session is not None:
            outside_session = outside_text.session_is_outside_text(model_session)
        else:
            outside_session = await asyncio.to_thread(outside_text.session_id_is_outside_text, row.get("session_id"))
        if outside_session and outside_text.refused_provider_request(
            request.method,
            normalized_upstream_path,
            vertex=vertex_target is not None,
            content_encoding=request.headers.get("content-encoding"),
            body=raw_body,
        ):
            await asyncio.to_thread(
                log_safe,
                action="broker_outside_text_write_rejected",
                params={"method": request.method, "path": request.url.path, "session_id": row.get("session_id")},
                result="denied",
                client_kind="broker",
            )
            raise HTTPException(status_code=403, detail=outside_text.REFUSAL_CODE)
    if not vertex_mode and parse_vertex_path(normalized_upstream_path) is not None:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "chat_provider_changed",
                "message": "Chat's AI provider changed after this conversation started. Start a new conversation.",
            },
        )
    if gateway_mode and not (is_messages_post or is_count_tokens_post):
        log_safe(
            action="broker_path_rejected",
            params={
                "upstream": "gateway",
                "raw_path": str(upstream_path)[:200],
                "session_id": row.get("session_id"),
            },
            result="denied",
            client_kind="broker",
        )
        raise HTTPException(status_code=404, detail={"code": "gateway_path_not_supported"})
    if (is_messages_post or vertex_target is not None) and row.get("session_id"):
        try:
            from app.chat.outside_observer import observe_completion

            await asyncio.to_thread(
                observe_completion, session_id=str(row["session_id"]), wire="anthropic", body=raw_body
            )
        except Exception:
            logger.warning("outside-content observer raised for a model request", exc_info=True)
    if vertex_mode:
        if vertex_target is not None:
            target_err = validate_vertex_target(
                vertex_target,
                getattr(chat_cfg, "vertex_project_id", ""),
                getattr(chat_cfg, "vertex_region", ""),
            )
            if target_err:
                # The sandbox's env only carries routing hints; THIS equality
                # check against instance config is what pins where spend lands.
                try:
                    audit_repo().log(
                        action="broker_vertex_target_rejected",
                        params={
                            "raw_path": str(upstream_path)[:200],
                            "session_id": row.get("session_id"),
                        },
                        result="denied",
                        client_kind="broker",
                    )
                except Exception:  # noqa: BLE001, S110 — audit logging must never break the deny path
                    pass
                raise HTTPException(status_code=403, detail={"code": target_err})
        elif not (is_messages_post or is_count_tokens_post):
            try:
                audit_repo().log(
                    action="broker_vertex_path_rejected",
                    params={
                        "raw_path": str(upstream_path)[:200],
                        "session_id": row.get("session_id"),
                    },
                    result="denied",
                    client_kind="broker",
                )
            except Exception:  # noqa: BLE001, S110 — audit logging must never break the deny path
                pass
            raise HTTPException(status_code=404, detail={"code": "vertex_path_not_supported"})

    # A completion spends tokens; count_tokens (either spelling) does not.
    is_completion = is_messages_post or (vertex_target is not None and vertex_target.model != COUNT_TOKENS_MODEL)

    native_copilot = (
        model_session is not None and model_session.relay_protocol_version == COPILOT_ROUTING_PROTOCOL_VERSION
    )

    async def require_native_copilot_rollout() -> None:
        if is_completion and native_copilot and not await asyncio.to_thread(copilot_enabled):
            raise HTTPException(status_code=403, detail={"code": "copilot_routing_unavailable"})

    await require_native_copilot_rollout()

    # Agent-as-API policy: per-agent model allowlist + monthly token budget
    # (Task 8, agent-profiles V1a). Sits BEFORE the credential fork below so
    # it covers all upstream modes (static key / WIF / dispatcher / vertex),
    # and raises BEFORE any token is spent. Sessions with no bound agent
    # (Slack, legacy, or a session predating this feature) resolve `agent_row`
    # to `None` and skip all of it — behavior is unchanged for them.
    agent_row: dict[str, Any] | None = None
    caller_user_id: str | None = None
    budget_headers: dict[str, str] = {}
    run_state: Optional[tuple[float, float]] = None
    if is_completion:
        # Off the event loop, and reusing `llm_scope_session` when the `llm`-scope
        # check above already read that row (issue #2246): this is 1-3
        # synchronous repo round-trips per completion, and on a single-worker
        # uvicorn every one of them blocks every other in-flight request while
        # it waits on the DB. That serialisation scales with in-flight LLM
        # calls and costs no CPU, which is exactly the shape of the
        # concurrency-ramp latency that made sandbox egress calls miss their
        # caller's deadline. Same rule the `llm`-scope read above states.
        agent_row, caller_user_id = await asyncio.to_thread(
            _agent_and_caller_for_ticket, row, llm_scope_session or row.get("_session")
        )
    if agent_row is not None:
        utility_models = getattr(chat_cfg, "agent_api_utility_models", []) or []
        if vertex_target is not None:
            model_err = check_model_value(vertex_target.model, agent_row, utility_models)
        else:
            model_err = check_model(raw_body, agent_row, utility_models)
        budget_headers, run_state = await _agent_policy_gate(
            row, agent_row, llm_scope_session or row.get("_session"), chat_cfg, model_err
        )
    if (
        is_completion
        and native_copilot
        and background_worker is None
        and not (agent_row is not None and agent_row.get("model"))
    ):
        from app.chat.copilot_policy import claude_tiers
        from app.chat.copilot_providers import default_model

        if await asyncio.to_thread(
            default_model, getattr(model_session, "surface", None)
        ) is not None or not await asyncio.to_thread(claude_tiers):
            raise HTTPException(status_code=403, detail={"code": "model_not_allowed"})

    # Opt-in LLM dispatcher (token-arbitrage PoC). When LLM_DISPATCHER_URL is
    # set, chat completions (POST /v1/messages) forward to the dispatcher
    # authenticated with the dispatcher's own team key — the key doubles as
    # the ledger identity for this deployment. Every other subpath
    # (count_tokens, ...) keeps the pinned Anthropic upstream: the dispatcher
    # only implements /v1/messages. The target host still never comes from
    # the agent-supplied request (env-configured, operator-owned). When set,
    # this takes precedence over llm_auth — including workload_identity —
    # for /v1/messages. Deliberately NO fallback to direct Anthropic on
    # dispatcher failure: silently bypassing the cost-routing PoC would
    # corrupt its measurements; the sandbox sees the ordinary upstream error.
    mark_broker("policy_budget_complete")
    dispatcher_url = os.environ.get("LLM_DISPATCHER_URL", "").strip().rstrip("/")
    # Never in vertex mode: the dispatcher speaks the first-party Messages
    # API. The boot gate refuses the combination; this guard is belt-and-braces.
    follows_main = bool(getattr(chat_cfg, "follows_main", False))
    use_dispatcher = (
        bool(dispatcher_url) and is_messages_post and not vertex_mode and not gateway_mode and not follows_main
    )
    if dispatcher_url and vertex_mode:
        logger.warning("LLM_DISPATCHER_URL is set but chat.llm.provider=vertex — dispatcher ignored")

    # Credential injection is the ONE thing that differs between auth modes; the
    # sandbox never carries either credential (it's added here, server-side).
    #   vertex                 → Authorization: Bearer <Google OAuth token from
    #                            ADC>; NO Anthropic credential exists at all.
    #   dispatcher opt-in      → x-api-key: <LLM_DISPATCHER_API_KEY>
    #   api_key (default)      → x-api-key: <static ANTHROPIC_API_KEY>
    #   workload_identity      → Authorization: Bearer <short-lived federated
    #                            token> + the oauth beta header OAuth-style
    #                            tokens require; NO static key exists.
    llm_auth = getattr(chat_cfg, "llm_auth", "api_key")
    wif_mode = (
        llm_auth == "workload_identity"
        and not use_dispatcher
        and not vertex_mode
        and not gateway_mode
        and not follows_main
    )
    gateway = None
    if vertex_mode:
        from app.auth.vertex_gcp import VertexAuthError, get_vertex_access_token

        try:
            # Offload the (synchronous, possibly network-bound) token
            # resolution/refresh so it can't stall the chat event loop.
            google_token = await asyncio.to_thread(get_vertex_access_token)
        except VertexAuthError as exc:
            # Full detail goes to the audit trail (server-side only); the
            # sandbox-facing caller gets a GENERIC message — never echo
            # credential-chain detail across the isolation boundary.
            try:
                audit_repo().log(
                    action="broker_vertex_token_failed",
                    params={"error": str(exc)[:500], "session_id": row.get("session_id")},
                    result="error",
                    client_kind="broker",
                )
            except Exception:  # noqa: BLE001, S110 — audit logging must never break the request path
                pass
            raise HTTPException(status_code=502, detail="vertex credential resolution failed") from exc
        headers["Authorization"] = f"Bearer {google_token}"
        # Vertex VALIDATES ``anthropic-beta`` and 400s the whole request on
        # any value it does not recognize (the first-party API ignores
        # unknowns). The kai-agent engine's SDK speaks first-party and sends
        # betas Vertex has never heard of — filter to the values Vertex
        # accepts (renaming where its spelling differs) and drop the rest.
        # Header names/values carry no secrets, so the drop is loggable.
        for _beta_key in list(headers.keys()):
            if _beta_key.lower() == "anthropic-beta":
                kept_betas, dropped_betas = sanitize_beta_header(headers.pop(_beta_key))
                if kept_betas:
                    headers["anthropic-beta"] = kept_betas
                if dropped_betas:
                    logger.info(
                        "vertex mode: dropped anthropic-beta value(s) the Vertex endpoint does not accept: %s",
                        ", ".join(dropped_betas),
                    )
    elif gateway_mode:
        from app.chat.llm_gateway import ChatGatewayUnavailable, resolve

        try:
            gateway = await asyncio.to_thread(resolve)
        except ChatGatewayUnavailable as exc:
            logger.warning("broker: chat gateway unavailable (%s): %s", exc.code, exc)
            raise HTTPException(
                status_code=503,
                detail={"code": exc.code, "message": "The chat LLM gateway is not set up on this instance."},
            ) from exc
        headers["Authorization"] = f"Bearer {gateway.api_key}"
        headers["x-api-key"] = gateway.api_key
    elif use_dispatcher:
        # strip() guards against trailing newlines/spaces from secret managers
        # (same normalization the URL gets above) — an invisible \n in the key
        # is a hard-to-debug dispatcher 401.
        dispatcher_key = os.environ.get("LLM_DISPATCHER_API_KEY", "").strip()
        if not dispatcher_key:
            # Misconfiguration (URL set, key missing) fails loud at the
            # dispatcher with a 401 — log it server-side so the operator sees
            # the cause; the sandbox-facing behavior stays a plain upstream 401.
            logger.warning(
                "LLM_DISPATCHER_URL is set but LLM_DISPATCHER_API_KEY is empty — "
                "forwarding without a key; the dispatcher will reject this request"
            )
        headers["x-api-key"] = dispatcher_key
    elif wif_mode:
        from app.auth.wif import WIFAuthError, get_federated_access_token
        from app.chat.llm_main import federation_env_missing

        if federation_env_missing():
            await asyncio.to_thread(_refuse_without_claude, chat_cfg)
        try:
            # Offload the (synchronous, network-bound, ~10s-timeout) token
            # exchange so a refresh can't stall the single-worker chat event
            # loop for the whole app.
            token = await asyncio.to_thread(get_federated_access_token)
        except WIFAuthError as exc:
            # The exchange error can carry up to 200 chars of Anthropic's raw
            # response body (org/rule/service-account ids on invalid_grant).
            # Record the full detail in the audit trail (server-side only, like
            # every other deny path here) and return a GENERIC message to the
            # sandbox-facing caller — never echo upstream error text across the
            # isolation boundary.
            try:
                audit_repo().log(
                    action="broker_wif_exchange_failed",
                    params={"error": str(exc)[:500], "session_id": row.get("session_id")},
                    result="error",
                    client_kind="broker",
                )
            except Exception:
                # Audit logging must never break the request path itself.
                pass
            raise HTTPException(
                status_code=502,
                detail="workload_identity token exchange failed",
            ) from exc
        headers["Authorization"] = f"Bearer {token}"
        _add_anthropic_beta(headers, "oauth-2025-04-20")
    elif follows_main:
        headers["x-api-key"] = await _main_provider_key(chat_cfg)
    else:
        headers["x-api-key"] = os.environ.get("ANTHROPIC_API_KEY", "")
        if not headers["x-api-key"]:
            await asyncio.to_thread(_refuse_without_claude, chat_cfg)

    # Outbound path/body: identical to the inbound pair everywhere except
    # vertex mode. A native Vertex path is REBUILT from its parsed, validated
    # groups (never the raw string); a Messages-format call is rewritten into
    # the Vertex shape (model body→URL, anthropic_version injected) so the
    # kai-agent engine and other Messages clients need no change.
    mark_broker("credential_complete")
    outbound_path = normalized_upstream_path
    outbound_body = raw_body
    if vertex_mode:
        if vertex_target is not None:
            outbound_path = vertex_target.upstream_path
            outbound_body = strip_unsupported_thinking_fields(raw_body)
        else:
            project_id = getattr(chat_cfg, "vertex_project_id", "")
            region = getattr(chat_cfg, "vertex_region", "")
            try:
                if is_messages_post:
                    outbound_path, outbound_body, _model = messages_to_vertex(raw_body, project_id, region)
                else:  # is_count_tokens_post — the only other path allowed above
                    outbound_path, outbound_body = count_tokens_to_vertex(raw_body, project_id, region)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail={"code": "vertex_body_invalid"}) from exc
        if has_thinking_binding_control(outbound_body):
            _add_anthropic_beta(headers, "thinking-binding-controls-2026-08-01")

    if gateway is not None:
        upstream_base = gateway.base_url
    elif use_dispatcher:
        upstream_base = dispatcher_url
    elif vertex_mode:
        upstream_base = vertex_upstream_base(getattr(chat_cfg, "vertex_region", ""))
    else:
        upstream_base = _ANTHROPIC_BASE_URL
    count_tokens_key: Optional[str] = None
    if is_count_tokens_post:
        count_tokens_key = broker_count_tokens_cache.cache_key(
            upstream_base, outbound_path, request.url.query, outbound_body, headers
        )
        cached_count = broker_count_tokens_cache.get(count_tokens_key)
        if cached_count is not None:
            return Response(content=cached_count.content, status_code=200, media_type=cached_count.media_type)
    # Stream-open the upstream call: status + headers arrive immediately, the
    # body stays unread. A 2xx SSE completion is then forwarded chunk-by-chunk
    # (StreamingResponse below) instead of buffered whole — buffering here
    # collapsed every token delta of the model's answer into one burst at
    # turn end, so the user stared at silence and then got the entire text
    # at once. No ``async with``: the client must outlive this handler for
    # the streaming case; the pass-through iterator's ``finally`` closes it.
    # Opt-in OTLP span per completion (src/observability/otel.py): opened
    # here, after every gate that could refuse the call, and closed where
    # the forward ends — in the stream's ``finally`` or after the buffered
    # read below — so its duration is the upstream's, not the gates'.
    #
    # The call's LABELS, on the other hand, are built for every completion
    # whether or not the export is on: the `llm_calls` ledger row below is
    # written either way (spec 3.1), and it is the on-instance record — the
    # OTLP span is the optional copy of it, not the other way round.
    if gateway is not None:
        upstream_label = "gateway"
    elif use_dispatcher:
        upstream_label = "dispatcher"
    else:
        upstream_label = "vertex" if vertex_mode else "anthropic"
    completion_context: Optional[LlmCallContext] = None
    requested_model: Optional[str] = None
    # Which chat turn this call belongs to (spec 3.2). The engine propagates
    # no trace context, so the turn announces itself over the coordination
    # backend and the broker reads it here — one small read per completion.
    # A `traceparent` request header would be preferred if the engine ever
    # sent one; until then this is the only link that exists.
    turn: Optional[TurnRecord] = None
    if is_completion:
        # The completion's own start, wall-clock — the reference finding A
        # compares the turn record's ``started_at`` against. Captured here,
        # before the coordination read, rather than reusing the monotonic
        # ``forward_started`` below (that clock has no wall-clock epoch to
        # compare against a published ISO timestamp with).
        completion_started_at = datetime.now(timezone.utc)
        turn = _turn_for_row(row, started_at=completion_started_at)
        completion_context = _completion_context(row, agent_row=agent_row, caller_user_id=caller_user_id, turn=turn)
        requested_model, _requested_stream = _completion_request_hints(raw_body, vertex_target)
    otel_span = None
    if completion_context is not None and _otel.is_enabled():
        try:
            # The turn's span normally lives in another process, so the
            # parent is a remote, non-recording context; the collector
            # stitches the two on the trace id.
            parent_context = _otel.remote_parent_context(turn.trace_id, turn.span_id) if turn else None
            otel_span = await _start_otel_completion_span(
                row=row,
                raw_body=raw_body,
                vertex_target=vertex_target,
                upstream=upstream_label,
                context=completion_context,
                parent_context=parent_context,
            )
        except Exception:  # noqa: BLE001 - a measurement must never cost a forward
            logger.debug("broker: could not open the completion span", exc_info=True)
            otel_span = None
    # The clock the record's `latency_ms` reads: wall time from just before
    # the upstream request to the end of the forward (stream end or buffered
    # read), so it measures the provider, not this instance's own gates.
    forward_started = time.monotonic()
    # The shared keep-alive client (see ``_UPSTREAM_LIMITS``), never closed here.
    client = _upstream_client()
    # Completion timing (app/chat/turn_usage.py::add_turn_timing): measured
    # from HERE — the first attempt's send, after every gate — to the last
    # upstream byte, so a retried 429 counts as the wait the caller really
    # sat through and a refused call counts for nothing. Recorded next to
    # the token usage below; tokens said what a turn cost, never how long
    # the model took.
    forward_started = time.perf_counter()
    # Retry loop for upstream rate limiting. A provider 429 (a Vertex
    # per-minute token/request quota is the usual one) means the request was
    # refused WITHOUT being processed, so replaying it is safe and normally
    # succeeds within a second or two. Without this, one quota blip became a
    # user-visible "Something went wrong" in the middle of a conversation —
    # the request is rebuilt each attempt because a sent httpx request is not
    # reusable, and the previous response is closed before the retry so the
    # connection returns to the pool.
    attempt = 0
    connect_retries = 0
    initial_outbound_path, initial_outbound_body = outbound_path, outbound_body
    initial_requested_model = requested_model
    active_call_id: str | None = None
    attempt_recorded = False
    routing_started = False
    while True:
        await require_native_copilot_rollout()
        attempt_recorded = False
        active_call_id = None
        outbound_path, outbound_body = initial_outbound_path, initial_outbound_body
        requested_model = initial_requested_model
        routed_attempt = None
        automatic = (
            await asyncio.to_thread(current_routing_policy)
            if is_completion and (routing_tier is not None or routing_reason is not None)
            else None
        )
        if fast_conversation or background_worker is not None or automatic is not None or routing_started:
            mark_broker("planned_authority_begin")
            fresh_row, fresh_agent, fresh_caller = await _routing_authority(request, raw_body, chat_cfg)
            if (
                fast_conversation
                or background_worker is not None
                or (automatic is not None and (fresh_agent is None or not fresh_agent.get("model")))
            ):
                if not is_messages_post or vertex_target is not None:
                    raise HTTPException(status_code=403, detail={"code": "copilot_routing_body_invalid"})
                routed_attempt = await prepare_routed_attempt(
                    fresh_row,
                    raw_body,
                    routing_tier or "",
                    routing_reason or "",
                    fresh_agent,
                    **({"timing": mark_broker} if fast_conversation else {}),
                )
                mark_broker("planned_authority_complete")
                routing_started = True
                await release_attempt(routed_attempt)
                active_call_id = routed_attempt.call_id
                agent_row, caller_user_id = fresh_agent, fresh_caller
                try:
                    selected_body = (
                        select_fast_body(raw_body)
                        if fast_conversation
                        else select_body(raw_body, routed_attempt.policy)
                    )
                    if fresh_agent is not None and check_model_value(routed_attempt.policy.model, fresh_agent, []):
                        raise HTTPException(status_code=403, detail={"code": "model_not_allowed"})
                    outbound_body = selected_body
                    outbound_path = normalized_upstream_path
                    if vertex_mode:
                        outbound_path, outbound_body, _ = messages_to_vertex(
                            selected_body,
                            getattr(chat_cfg, "vertex_project_id", ""),
                            getattr(chat_cfg, "vertex_region", ""),
                        )
                        selected_vertex_body = json.loads(outbound_body)
                        selected_output = selected_vertex_body.get("output_config")
                        selected_vertex_body["output_config"] = {
                            **(selected_output if isinstance(selected_output, dict) else {}),
                            "effort": routed_attempt.policy.reasoning_effort,
                        }
                        outbound_body = json.dumps(selected_vertex_body).encode()
                    requested_model = routed_attempt.policy.model
                    turn = _turn_for_row(fresh_row, started_at=datetime.now(UTC))
                    if turn is None or turn.turn_id != routed_attempt.turn_id:
                        raise HTTPException(status_code=403, detail={"code": "copilot_routing_turn_inactive"})
                    completion_context = _completion_context(
                        fresh_row,
                        agent_row=fresh_agent,
                        caller_user_id=fresh_caller,
                        turn=turn,
                        job_id=routed_attempt.authority.get("job_id"),
                    )
                except BaseException:
                    await release_attempt(routed_attempt)
                    raise

        async def count_input(
            body: bytes = outbound_body, model: Optional[str] = requested_model, sent: Dict[str, str] = headers
        ) -> Optional[int]:
            if use_dispatcher:
                return None
            target = await asyncio.to_thread(
                _count_request, body, model, upstream_base=upstream_base, vertex_mode=vertex_mode, chat_cfg=chat_cfg
            )
            return await _count_input_tokens(client, target, sent)

        budget_cap = await _capped_to_run_budget(row, outbound_body, run_state, requested_model, count=count_input)
        outbound_body = budget_cap.body
        attempt_started = time.monotonic()
        record_started = attempt_started if routing_started else forward_started
        redial = False
        routed_body = None
        if routed_attempt is not None:
            planned = routed_attempt

            async def authorize_body(planned=planned):
                await require_native_copilot_rollout()
                mark_broker("physical_authority_begin")
                current_row, current_agent, _ = await _routing_authority(request, raw_body, chat_cfg)
                authorized = await prepare_routed_attempt(
                    current_row,
                    raw_body,
                    routing_tier or "",
                    routing_reason or "",
                    current_agent,
                    expected=planned,
                    **({"timing": mark_broker} if fast_conversation else {}),
                )
                mark_broker("physical_authority_complete")
                if fast_conversation:
                    logger.info(
                        "chat_timing_v1 %s",
                        json.dumps(
                            {
                                "kind": "copilot_broker",
                                "chat_id": row.get("session_id"),
                                "turn_id": authorized.turn_id,
                                "call_id": authorized.call_id,
                                "origin_ns": broker_origin_ns,
                                "elapsed_ms": round((monotonic_ns() - broker_origin_ns) / 1_000_000, 3),
                                "points_ms": [
                                    (stage, round((at - broker_origin_ns) / 1_000_000, 3))
                                    for stage, at in broker_points
                                ],
                            },
                            separators=(",", ":"),
                        ),
                    )
                return authorized

            routed_body = RoutedRequestBody(outbound_body, authorize_body)

        async def native_body(body: bytes = outbound_body):
            await require_native_copilot_rollout()
            yield body

        guarded_native_body = native_copilot and is_completion and routed_body is None
        if vertex_mode:
            from src.llm_vertex_labels import label_headers

            headers = {k: v for k, v in headers.items() if not is_label_header(k)} | label_headers(
                completion_context.workload if completion_context is not None else "chat"
            )
        try:
            upstream_req = client.build_request(
                request.method,
                # `outbound_path` — either the SAME canonical value the policy /
                # budget / dispatcher gates classified on above, or (vertex mode)
                # a path rebuilt from that value's parsed+validated groups — so
                # the guard and the real destination can never disagree
                # (dot-segments already refused, slashes already collapsed).
                f"{upstream_base}{outbound_path}",
                content=routed_body
                if routed_body is not None
                else native_body()
                if guarded_native_body
                else outbound_body,
                headers={**headers, "Content-Length": str(len(outbound_body))}
                if routed_body is not None or guarded_native_body
                else headers,
                params=request.query_params,
            )
            if routed_body is not None:
                upstream_req.extensions["trace"] = routed_body.trace
                upstream_req.extensions["timeout"]["write"] = 5.0
            try:
                try:
                    if routed_body is None:
                        resp = await client.send(upstream_req, stream=True)
                    else:
                        try:
                            async with asyncio.timeout(None) as deadline:
                                routed_body.deadline = deadline
                                try:
                                    resp = await client.send(upstream_req, stream=True)
                                finally:
                                    await routed_body.aclose()
                        except TimeoutError as exc:
                            raise httpx.WriteTimeout(
                                "Routed provider body dispatch deadline reached", request=upstream_req
                            ) from exc
                finally:
                    if routed_body is not None:
                        await routed_body.aclose()
                    if routed_attempt is not None:
                        await release_attempt(routed_attempt)
                        routed_attempt = None
            except _CONNECT_RETRY_ERRORS as exc:
                # Nothing reached the upstream yet (see _CONNECT_RETRY_ERRORS).
                # The second failure falls through to the typed 503 below.
                if connect_retries >= _MAX_CONNECT_RETRIES:
                    raise
                connect_retries += 1
                redial = True
                logger.warning(
                    "broker: %s connect to %s failed (%s) after %.1fs; re-dialling once",
                    upstream_label,
                    outbound_path,
                    type(exc).__name__,
                    time.monotonic() - attempt_started,
                )
                # The failed attempt keeps its own ledger row, exactly as a
                # call that failed outright does: re-dialling must not make a
                # flaky egress look healthy in `llm_calls`. No span ids -- the
                # completion's span describes the call's final outcome.
                if completion_context is not None and not attempt_recorded:
                    _record_completion(
                        call_id=active_call_id,
                        context=completion_context,
                        span=None,
                        upstream=upstream_label,
                        model_requested=requested_model,
                        usage=None,
                        status_code=None,
                        latency_ms=int((time.monotonic() - attempt_started) * 1000),
                        summary=_otel.CompletionSummary(),
                        error=exc,
                    )
                    attempt_recorded = True
        except httpx.TransportError as exc:
            if routed_attempt is not None:
                await release_attempt(routed_attempt)
            # The upstream (Anthropic / dispatcher / Vertex) could not be
            # reached AT ALL — connection refused, DNS failure, or a connect
            # that timed out — never a completed call the provider itself
            # rejected (that path forwards the real status above/below and is
            # classified separately by `_record_llm_health`). Left unhandled,
            # this reached the sandbox's own HTTP client as an opaque,
            # retry-hostile 500 with no signal beyond a raw transport-error
            # string — the chat surface's `chatErrorCopy` classifies THAT
            # text defensively, but the honest fix is a typed response here:
            # a 503 with `Retry-After` and a cataloged health signal, exactly
            # like the 401/403/400 branch below gives the admin readiness
            # banner (#884's own precedent, extended to "never got a response
            # at all"). Not retried by this loop — a genuine connection
            # failure rarely clears within the loop's own short backoff, and
            # the typed 503 already tells the caller to retry on its own --
            # except a failed CONNECT, which the inner handler re-dials once.
            # The shared client is NOT closed: other calls are using it.
            from app.chat.readiness import record_llm_runtime_failure

            diag = record_llm_runtime_failure(request.app.state, None, str(exc))
            try:
                audit_repo().log(
                    action="broker_llm_unreachable",
                    params={"reason": diag.get("reason"), "detail": diag.get("detail")},
                    result="error",
                    client_kind="broker",
                )
            except Exception:
                # Audit logging must never break the deny path itself.
                pass
            # The same record every other outcome gets: a call that never
            # reached the provider is a zero-cost error row, and its span is
            # finished here rather than abandoned mid-flight (an unended span
            # is never exported at all, so this branch used to drop the whole
            # completion from the trace as well as from the ledger).
            if completion_context is not None and not attempt_recorded:
                _record_completion(
                    call_id=active_call_id,
                    context=completion_context,
                    span=otel_span,
                    upstream=upstream_label,
                    model_requested=requested_model,
                    usage=None,
                    status_code=None,
                    latency_ms=int((time.monotonic() - record_started) * 1000),
                    summary=_otel.CompletionSummary(),
                    error=exc,
                )
            if otel_span is not None:
                _otel.end_completion_span(
                    otel_span,
                    error=exc,
                    workload=completion_context.workload if completion_context is not None else None,
                    session_id=completion_context.session_id if completion_context is not None else None,
                )
            raise HTTPException(
                status_code=503,
                detail={
                    "code": "llm_upstream_unreachable",
                    "message": "The instance is restarting or temporarily unavailable — try again in a minute.",
                },
                headers={"Retry-After": "30"},
            ) from exc
        except BaseException as _exc:
            if routed_attempt is not None:
                await release_attempt(routed_attempt)
            if completion_context is not None and not attempt_recorded:
                # A call that never returned is still a call: a zero-cost
                # error row, so a burst of them shows up in the ledger
                # instead of looking like traffic that simply stopped.
                _record_completion(
                    call_id=active_call_id,
                    context=completion_context,
                    span=otel_span,
                    upstream=upstream_label,
                    model_requested=requested_model,
                    usage=None,
                    status_code=None,
                    latency_ms=int((time.monotonic() - record_started) * 1000),
                    summary=_otel.CompletionSummary(),
                    error=_exc,
                )
            if otel_span is not None:
                _otel.end_completion_span(
                    otel_span,
                    error=_exc,
                    workload=completion_context.workload if completion_context is not None else None,
                    session_id=completion_context.session_id if completion_context is not None else None,
                )
            raise
        retried_resp: httpx.Response | None = None
        if redial:
            delay = _connect_retry_delay()
        elif resp.status_code not in _RETRYABLE_UPSTREAM_STATUSES or attempt >= _MAX_UPSTREAM_RETRIES:
            break
        else:
            delay = _retry_after_seconds(resp, attempt)
            retried_resp = resp
            attempt += 1
            logger.info(
                "broker: upstream %s on %s — retry %s/%s in %.2fs",
                resp.status_code,
                outbound_path,
                attempt,
                _MAX_UPSTREAM_RETRIES,
                delay,
            )
        try:
            if retried_resp is not None:
                # Drain the (small) 429 body before closing: httpcore returns
                # a connection to the pool only once its response was read in
                # full, so closing it unread would re-dial -- and take a new
                # NAT port -- on every rate-limit retry. The close is in a
                # ``finally`` because the drain is a cancellation point: a
                # caller walking away mid-body must still release the
                # connection, and the handler below records the call.
                retry_body = b""
                try:
                    retry_body = await retried_resp.aread()
                except Exception:  # noqa: BLE001 - a body that will not read just costs the connection
                    logger.debug("broker: could not drain a 429 body before retrying", exc_info=True)
                finally:
                    await retried_resp.aclose()
                if active_call_id is not None and completion_context is not None:
                    _record_completion(
                        call_id=active_call_id,
                        context=completion_context,
                        span=None,
                        upstream=upstream_label,
                        model_requested=requested_model,
                        usage=parse_usage(retry_body, retried_resp.headers.get("content-type", "")),
                        status_code=retried_resp.status_code,
                        latency_ms=int((time.monotonic() - attempt_started) * 1000),
                        summary=_otel.CompletionSummary(),
                    )
                    attempt_recorded = True
                    retry_summary = _otel.describe_completion(
                        request_body=None,
                        response_body=retry_body,
                        content_type=retried_resp.headers.get("content-type", ""),
                        capture_response_metadata=True,
                    )
                    await record_model_response(
                        active_call_id, completion_context, retry_summary, status_code=retried_resp.status_code
                    )
            await asyncio.sleep(delay)
        except BaseException as _exc:
            if completion_context is not None and not attempt_recorded:
                # A call that never returned is still a call: a zero-cost
                # error row, so a burst of them shows up in the ledger
                # instead of looking like traffic that simply stopped.
                _record_completion(
                    call_id=active_call_id,
                    context=completion_context,
                    span=otel_span,
                    upstream=upstream_label,
                    model_requested=requested_model,
                    usage=None,
                    status_code=None,
                    latency_ms=int((time.monotonic() - record_started) * 1000),
                    summary=_otel.CompletionSummary(),
                    error=_exc,
                )
            if otel_span is not None:
                _otel.end_completion_span(
                    otel_span,
                    error=_exc,
                    workload=completion_context.workload if completion_context is not None else None,
                    session_id=completion_context.session_id if completion_context is not None else None,
                )
            raise
    # The response head is the first upstream byte of a buffered reply, and
    # the fallback first-byte mark for a stream that ends before its first
    # chunk arrives.
    upstream_head_at = time.perf_counter()
    # A 401 in vertex mode means the cached Google token was revoked before
    # its declared expiry — drop it so the next request re-resolves.
    if vertex_mode and resp.status_code == 401:
        from app.auth.vertex_gcp import clear_token_cache as clear_vertex_token_cache

        clear_vertex_token_cache()
    # A 401 in WIF mode means the cached token was revoked before its declared
    # expiry — drop it so the next request re-mints.
    if wif_mode and resp.status_code == 401:
        from app.auth.wif import clear_token_cache

        clear_token_cache()

    ctype = resp.headers.get("content-type", "")
    usage_turn_id = completion_context.turn_id if completion_context is not None else None
    if 200 <= resp.status_code < 300 and ctype.startswith("text/event-stream"):
        # A 2xx forward clears any stale credential diagnostic — the health
        # recorder only reads the status on the success path, so it is safe
        # to call before the body has been consumed.
        _record_llm_health(request.app.state, resp)

        # ``aiter_bytes`` (not ``aiter_raw``) so httpx undoes any upstream
        # ``Content-Encoding`` — that header is not forwarded, so passing
        # still-compressed raw bytes through would corrupt the stream.
        # Cleanup lives in a try/finally INSIDE the iterator, not a Starlette
        # ``background=`` task: the background callback only runs on the
        # happy path, so a client disconnect or upstream drop mid-stream
        # (routine for completions running tens of seconds) would leak the
        # upstream response + per-request client — the finalized/abandoned
        # generator still runs its ``finally`` (RBAC review on #1020).
        #
        # Usage recording (streaming path): the buffered recording below
        # never runs for a 2xx SSE stream, so a mirror of it lives in the
        # iterator's ``finally`` — the passthrough bytes are collected
        # (capped, skip-on-overflow) and parsed once the stream ends.
        # Without this, ordinary streamed turns never reach the llm_usage
        # ledger and per-agent monthly budgets never fire. Running in
        # ``finally`` also catches a client disconnect mid-stream: the
        # partial body still carries ``message_start``'s input tokens.
        # Turn-usage counters (app/chat/turn_usage.py) are recorded for ANY
        # session-bound completion — the agent gate below is only for the
        # llm_usage budget ledger. Without this, an agent-less session's
        # bytes were never even mirrored for parsing.
        turn_session_id = row.get("session_id") if is_completion else None
        collect_usage = (agent_row is not None or turn_session_id is not None) and resp.status_code == 200
        collected = bytearray()
        state: dict[str, Any] = {
            "overflow": False,
            "first_byte_at": None,
            "exhausted": False,
            "upstream_failed": False,
            "bytes_forwarded": 0,
        }
        # The bounded edges kept for EVERY streamed completion regardless of
        # the full mirror's own overflow state: a 64 KiB append-only head and
        # a 64 KiB rolling tail (whole chunks, so the cap is approximate, not
        # exact). Anthropic's usage lives in `message_start` (first bytes)
        # and `message_delta` (last bytes), so these two windows are what a
        # completion whose body blew past `_SSE_USAGE_COLLECT_MAX_BYTES`
        # falls back to (`parse_usage_from_edges` below) — tokens, cost,
        # model and stop reason survive; only the content summary is lost.
        head = bytearray()
        tail: collections.deque[bytes] = collections.deque()
        tail_bytes = 0
        # Mirror the passthrough bytes when SOMETHING downstream reads them:
        # the budget ledger, the span, or the call record (which is built for
        # every completion, export on or off).
        mirror_body = collect_usage or otel_span is not None or completion_context is not None

        async def _passthrough():
            nonlocal tail_bytes
            try:
                async for chunk in resp.aiter_bytes():
                    if state["first_byte_at"] is None:
                        state["first_byte_at"] = time.perf_counter()
                    state["bytes_forwarded"] += len(chunk)
                    if mirror_body:
                        if len(head) < _SSE_EDGE_BYTES:
                            head.extend(chunk[: _SSE_EDGE_BYTES - len(head)])
                        tail.append(chunk)
                        tail_bytes += len(chunk)
                        while len(tail) > 1 and tail_bytes - len(tail[0]) >= _SSE_EDGE_BYTES:
                            tail_bytes -= len(tail.popleft())
                        if not state["overflow"]:
                            if len(collected) + len(chunk) <= _SSE_USAGE_COLLECT_MAX_BYTES:
                                collected.extend(chunk)
                            else:
                                state["overflow"] = True
                    yield chunk
                # Reached only when the upstream ran to its natural end AND
                # the client consumed all of it — a drop on either side
                # leaves this False and the timing below unrecorded.
                state["exhausted"] = True
            except httpx.HTTPError:
                state["upstream_failed"] = True
                raise
            finally:
                # Returns the connection to the shared pool; the client stays open.
                await resp.aclose()
                body = bytes(collected)
                # Parsed ONCE for all three consumers below (budget ledger,
                # call record, span) — the same figures, by construction. An
                # overflowed stream recovers usage from the edges instead of
                # losing it outright (spec 3.1).
                if state["overflow"]:
                    usage = parse_usage_from_edges(bytes(head), b"".join(tail), ctype)
                else:
                    usage = parse_usage(body, ctype)
                if collect_usage:
                    try:
                        if state["overflow"]:
                            logger.warning(
                                "usage recovered from stream edges; content summary truncated "
                                "(session %s, stream exceeded %d bytes)",
                                row.get("session_id"),
                                _SSE_USAGE_COLLECT_MAX_BYTES,
                            )
                        if usage and agent_row is not None:
                            usage_accumulator.add(
                                {
                                    **usage,
                                    "id": str(uuid.uuid4()),
                                    "agent_id": agent_row["id"],
                                    "user_id": agent_row.get("owner_user_id"),
                                    "caller_user_id": caller_user_id,
                                    "session_id": row.get("session_id"),
                                }
                            )
                        if usage and turn_session_id:
                            add_turn_usage(turn_session_id, usage, turn_id=usage_turn_id)
                    except Exception:
                        logger.exception(
                            "llm usage recording failed for agent %s (stream already forwarded)",
                            agent_row.get("id"),
                        )
                summary = None
                record = None
                # No refusal to classify here: this branch is entered only
                # for a 2xx `text/event-stream` (see the guard above), so a
                # failing status always takes the buffered path below, and
                # that is where the provider's `error.type` is read.
                if completion_context is not None and not attempt_recorded:
                    summary = _otel.describe_completion(
                        request_body=raw_body,
                        response_body=bytes(head) if state["overflow"] else body,
                        content_type=ctype,
                        response_truncated=state["overflow"],
                        capture_response_metadata=active_call_id is not None,
                    )
                    if state["overflow"] and usage:
                        # `describe_completion` never re-parses a truncated
                        # body — stop reason and stream-completeness come
                        # from the tail's own `message_delta` instead.
                        summary.stop_reason = usage.get("stop_reason")
                        summary.stream_complete = bool(usage.get("stop_reason"))
                    if state["overflow"]:
                        summary.stream_error_type = _otel.sse_error_type(b"".join(tail))
                        summary.stream_error_message = _otel.sse_error_message(b"".join(tail))
                    record = _record_completion(
                        call_id=active_call_id,
                        context=completion_context,
                        span=otel_span,
                        upstream=upstream_label,
                        model_requested=requested_model,
                        usage=usage,
                        status_code=resp.status_code,
                        latency_ms=int((time.monotonic() - record_started) * 1000),
                        summary=summary,
                        response_truncated=state["overflow"],
                        stream_ended_by="upstream" if state["exhausted"] or state["upstream_failed"] else "client",
                        bytes_forwarded=state["bytes_forwarded"],
                    )
                    await _note_capped_stop(
                        completion_context,
                        budget_cap.max_tokens,
                        summary.stop_reason,
                        run_state=run_state,
                        model=requested_model,
                        usage=usage,
                    )
                if turn_session_id and resp.status_code == 200 and state["exhausted"]:
                    # Independent of the usage parse above (an over-long
                    # stream still took its time), but NOT of the stream
                    # finishing: a completion cut short — the upstream
                    # dropping, the client walking away — is not a
                    # completion, and its truncated wall time would pull
                    # every latency average toward whatever aborted it.
                    # The partial usage above is still recorded: tokens
                    # were spent either way, time was not fully measured.
                    _record_completion_timing(
                        turn_session_id,
                        forward_started,
                        state["first_byte_at"] or upstream_head_at,
                        turn_id=usage_turn_id,
                    )
                if otel_span is not None:
                    _otel.end_completion_span(
                        otel_span,
                        status_code=resp.status_code,
                        usage=usage,
                        request_body=raw_body,
                        response_body=body,
                        content_type=ctype,
                        response_truncated=state["overflow"],
                        summary=summary,
                        cost_usd=record.cost_usd if record is not None else None,
                        workload=completion_context.workload if completion_context is not None else None,
                        session_id=completion_context.session_id if completion_context is not None else None,
                    )
                if summary is not None:
                    await record_model_response(
                        active_call_id,
                        completion_context,
                        summary,
                        status_code=resp.status_code,
                        body_complete=state["exhausted"] and not state["upstream_failed"],
                        response_truncated=state["overflow"],
                    )

        return StreamingResponse(
            _passthrough(),
            status_code=resp.status_code,
            media_type=ctype,
            headers=_passthrough_response_headers(resp) or None,
        )

    # Non-stream responses (JSON endpoints such as count_tokens, upstream
    # errors): buffer exactly as before — the credential diagnostics below
    # inspect the (small) body.
    buffered_response = resp
    try:
        await buffered_response.aread()
    except httpx.HTTPError:
        if buffered_response.status_code != 429:
            raise
        resp = httpx.Response(
            429,
            headers={"retry-after": buffered_response.headers.get("retry-after", "30")},
            json={
                "error": {
                    "type": "rate_limit_error",
                    "message": "The provider rate limit response could not be read. Retry the request later.",
                }
            },
        )
    finally:
        await buffered_response.aclose()

    if 400 <= resp.status_code < 500:
        _log_upstream_client_error(resp, upstream=upstream_label, path=outbound_path)

    # Surface an actionable operator diagnostic for LLM-credential failures.
    # An auth (401/403) or credit-exhaustion (400) response otherwise reaches
    # the in-sandbox agent and becomes an opaque synthetic assistant message —
    # operators get no clear signal the cause is the LLM credential (#884). We
    # classify it (reusing readiness.classify_llm_failure) into a health signal
    # the admin readiness banner reads, and audit it (never the key itself).
    _record_llm_health(request.app.state, resp)

    # Usage recording (Task 8): AFTER the forward completes, for every
    # upstream mode. Buffered into `usage_accumulator` (bulk-flushed to the
    # llm_usage ledger — never one synchronous write per LLM call) rather
    # than written here. Must never break the response path: any parse/add
    # failure is caught and logged, not raised.
    turn_session_id = row.get("session_id") if is_completion else None
    # Parsed ONCE for all three consumers below (budget ledger, call record,
    # span) — the same figures, by construction.
    usage = parse_usage(resp.content, ctype) if resp.status_code == 200 else None
    if turn_session_id and resp.status_code == 200:
        _record_completion_timing(turn_session_id, forward_started, upstream_head_at, turn_id=usage_turn_id)
    if (agent_row is not None or turn_session_id is not None) and resp.status_code == 200:
        try:
            if usage and turn_session_id:
                add_turn_usage(turn_session_id, usage, turn_id=usage_turn_id)
            if usage and agent_row is not None:
                usage_accumulator.add(
                    {
                        **usage,
                        "id": str(uuid.uuid4()),
                        "agent_id": agent_row["id"],
                        "user_id": agent_row.get("owner_user_id"),
                        "caller_user_id": caller_user_id,
                        "session_id": row.get("session_id"),
                    }
                )
        except Exception:
            logger.exception(
                "llm usage recording failed for agent %s (response already forwarded)", agent_row.get("id")
            )
    summary = None
    record = None
    # One classification for the ledger row AND the span, so a joined
    # observability view never sees `overloaded_error` on one side and `529`
    # on the other. Every failing status lands here (the streaming branch
    # above is 2xx-only), so this is the one place a refusal is read.
    refusal = _upstream_error_type(resp.content) if resp.status_code >= 400 else None
    if completion_context is not None and not attempt_recorded:
        refusal_reason = (
            _upstream_error_reason(resp.content, resp.status_code, refusal) if resp.status_code >= 400 else None
        )
        summary = _otel.describe_completion(
            request_body=raw_body,
            response_body=resp.content,
            content_type=ctype,
            capture_response_metadata=active_call_id is not None,
        )
        record = _record_completion(
            call_id=active_call_id,
            context=completion_context,
            span=otel_span,
            upstream=upstream_label,
            model_requested=requested_model,
            usage=usage,
            status_code=resp.status_code,
            latency_ms=int((time.monotonic() - record_started) * 1000),
            summary=summary,
            upstream_error_type=refusal,
            upstream_error_reason=refusal_reason,
        )
        await _note_capped_stop(
            completion_context,
            budget_cap.max_tokens,
            summary.stop_reason,
            run_state=run_state,
            model=requested_model,
            usage=usage,
        )
    if otel_span is not None:
        _otel.end_completion_span(
            otel_span,
            status_code=resp.status_code,
            usage=usage,
            request_body=raw_body,
            response_body=resp.content,
            content_type=ctype,
            summary=summary,
            cost_usd=record.cost_usd if record is not None else None,
            workload=completion_context.workload if completion_context is not None else None,
            session_id=completion_context.session_id if completion_context is not None else None,
            upstream_error_type=refusal,
        )
    if summary is not None:
        await record_model_response(active_call_id, completion_context, summary, status_code=resp.status_code)

    if count_tokens_key is not None:
        broker_count_tokens_cache.put(
            count_tokens_key, resp.status_code, resp.content, resp.headers.get("content-type")
        )

    return _to_response(resp, budget_headers)


# LLM-credential failure statuses worth an operator signal: auth (invalid /
# expired / unfunded-permission key), 400 (candidate "credit balance too low"),
# and 429 — a rate limit that SURVIVED ``_MAX_UPSTREAM_RETRIES`` is no longer a
# blip, it is sustained quota exhaustion, and without a signal here the only
# person who learns about it is whoever's chat happens to be open at the time.
# Other 4xx/5xx are the agent's own request errors, not a credential fault.
_LLM_DIAG_STATUSES = (400, 401, 403, 429)


def _anthropic_error_message(resp: httpx.Response) -> str:
    """Best-effort extract the provider error message from an error response.

    The Anthropic API returns ``{"error": {"type": ..., "message": ...}}`` on
    failures; fall back to raw text. Never raises."""
    try:
        body = resp.json()
        err = body.get("error") if isinstance(body, dict) else None
        if isinstance(err, dict) and err.get("message"):
            return str(err["message"])
    except Exception:
        pass
    try:
        return resp.text[:500]
    except Exception:
        return ""


def _log_upstream_client_error(resp: httpx.Response, *, upstream: str, path: str) -> None:
    """Log why the provider refused a call: its error ``type`` and ``message``,
    truncated, plus the provider's request id for a support ticket.

    The ledger row carries only the status code, which left every 400 a
    mystery after the fact. Only the provider's own error object is read --
    never the request (it carries the conversation) and never headers (the
    outbound ones carry the credential) -- and any span the provider quoted
    from the request is redacted (``_QUOTED_SPAN_RE``). Never raises."""
    try:
        err_type = ""
        message = ""
        try:
            body = resp.json()
            err = body.get("error") if isinstance(body, dict) else None
            if isinstance(err, dict):
                err_type = str(err.get("type") or err.get("status") or "")
                message = str(err.get("message") or "")
        except Exception:  # noqa: BLE001 - not JSON; fall back to the raw text
            message = resp.text
        message = _QUOTED_SPAN_RE.sub("<redacted>", " ".join(message.split()))[:_UPSTREAM_ERROR_LOG_MAX_CHARS]
        logger.warning(
            "broker: upstream %s refused %s with %s: type=%s message=%r request_id=%s",
            upstream,
            path,
            resp.status_code,
            err_type or "-",
            message,
            resp.headers.get("request-id") or resp.headers.get("x-request-id") or "-",
        )
    except Exception:
        logger.debug("broker: could not log the upstream error body", exc_info=True)


def _record_completion_timing(
    session_id: str, started: float, first_byte_at: float, *, turn_id: str | None = None
) -> None:
    """Hand one 2xx completion's wall time and first-byte latency to the
    session's turn counters (``app/chat/turn_usage.py``), where ChatManager
    sums them per turn onto the assistant message. ``started`` /
    ``first_byte_at`` are ``time.perf_counter()`` marks; "now" is the last
    upstream byte. Never raises — ``add_turn_timing`` swallows everything."""
    now = time.perf_counter()
    add_turn_timing(
        session_id,
        duration_ms=int((now - started) * 1000),
        ttfb_ms=int((first_byte_at - started) * 1000),
        turn_id=turn_id,
    )


def _refuse_without_claude(chat_cfg: Any) -> None:
    from app.chat.copilot_providers import chat_needs_claude
    from app.chat.llm_main import NO_CLAUDE, refusal_message, switch_on

    if not switch_on() or chat_needs_claude(chat_cfg):
        return
    logger.warning("broker: a Claude call reached the broker, but chat has no Claude credential")
    raise HTTPException(status_code=503, detail={"code": NO_CLAUDE, "message": refusal_message(NO_CLAUDE, "")})


async def _main_provider_key(chat_cfg: Any) -> str:
    from app.chat.llm_main import NO_KEY, NOT_CLAUDE, main_anthropic_key, refusal_message

    kind = getattr(chat_cfg, "main_kind", "")
    if getattr(chat_cfg, "llm_provider", "") != "anthropic":
        raise HTTPException(status_code=503, detail={"code": NOT_CLAUDE, "message": refusal_message(NOT_CLAUDE, kind)})
    key = await asyncio.to_thread(main_anthropic_key)
    if not key:
        logger.warning("broker: chat follows the main AI provider, which has no key")
        raise HTTPException(status_code=503, detail={"code": NO_KEY, "message": refusal_message(NO_KEY, kind)})
    return key


def _record_llm_health(app_state: Any, resp: httpx.Response) -> None:
    """Record or clear the runtime LLM-credential diagnostic from a forward.

    A successful (2xx) forward clears any stale signal; an auth/credit failure
    records a classified, key-free diagnostic + an audit row. Never raises."""
    from app.chat.readiness import clear_llm_runtime_diagnostic, record_llm_runtime_failure

    status = resp.status_code
    if 200 <= status < 300:
        clear_llm_runtime_diagnostic(app_state)
        return
    if status not in _LLM_DIAG_STATUSES:
        return
    message = _anthropic_error_message(resp)
    # A plain 400 that isn't a credit-balance error is an agent request bug, not
    # a credential fault — don't raise a false operator alarm for it.
    if status == 400 and "credit" not in message.lower():
        return
    diag = record_llm_runtime_failure(app_state, status, message)
    try:
        audit_repo().log(
            action="broker_llm_auth_failure",
            params={"reason": diag.get("reason"), "status_code": status, "detail": diag.get("detail")},
            result="error",
            client_kind="broker",
        )
    except Exception:
        # Audit logging must never break the request path itself.
        pass


# Git broker for agents (§D, `app/api/broker_git.py`) — mounted under this
# router so it shares the `/api/broker` prefix, tag and ticket dependency.
# Imported last, once `require_broker_ticket` exists.
from app.api.broker_git import build_router as _build_git_router  # noqa: E402

router.include_router(_build_git_router(require_broker_ticket))

from app.api.broker_knowledge_repository import build_router as _build_knowledge_repository_router  # noqa: E402

router.include_router(_build_knowledge_repository_router(require_broker_ticket))

from app.api.broker_openai import build_router as _build_openai_router  # noqa: E402

router.include_router(_build_openai_router(require_broker_ticket))
