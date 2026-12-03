"""MCP client wrapper for the inbound Universal MCP connector.

Wraps the official ``mcp`` Python SDK with a small uniform interface used by
``extractor.py`` (materialize) and ``app/api/mcp/passthrough.py`` (live).
``stdio`` sessions are pooled by default — a warm subprocess is reused across
calls (see ``connectors/mcp/session_pool.py``; switch ``mcp_session_pool`` to
go back to a process per call). ``http``/``sse`` stay per-call connect/
disconnect — they have no spawn to amortize.

Supports three transports:

* ``stdio``  — subprocess launched with ``command`` + ``args``
* ``http``   — Streamable HTTP transport (MCP 2025-03-26+, recommended)
* ``sse``    — legacy SSE transport (HTTP+SSE, MCP 2024-11-05)

Auth is opt-in via ``auth_method`` (``bearer`` / ``basic`` / ``none``) +
``auth_secret_env`` (name of env var holding the token). When the env var
is absent at call time we fall through to anonymous — the POC pattern
matches how ``connectors/keboola`` + ``connectors/bigquery`` already gate
secrets through env, ahead of the §4 vault landing.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import os
import threading
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any, AsyncIterator, Awaitable, Callable, Dict, List, Optional, Tuple

import anyio
import httpx2
from mcp import ClientSession, StdioServerParameters
from mcp.client.sse import sse_client
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.exceptions import MCPError

from connectors.mcp.bounded_session import BoundedClientSession, tool_schema_namespace
from connectors.mcp.run_sessions import RunSessions
from src import mcp_call_timings

if TYPE_CHECKING:
    from src.wallet.access_network import PinnedConnection

logger = logging.getLogger(__name__)

_STREAMABLE_HTTP_TIMEOUT = httpx2.Timeout(30.0, read=300.0)


def exc_summary(exc: BaseException) -> str:
    """Flatten an exception — including (Base)ExceptionGroup trees — to its
    leaf causes.

    This client's HTTP transports raise through an anyio TaskGroup, so the
    real failure (an httpx 401, or an ``McpError`` carrying the upstream's
    actionable message) arrives wrapped in an ExceptionGroup whose ``str()``
    is just "unhandled errors in a TaskGroup (1 sub-exception)" — useless to
    surface. Callers that stringify our exceptions for humans or agents
    (admin connect probes, the passthrough 502 detail) should route through
    this instead. First line only, deduplicated.
    """
    subs = getattr(exc, "exceptions", None)
    if subs:
        leaves: List[str] = []
        for sub in subs:
            s = exc_summary(sub)
            if s not in leaves:
                leaves.append(s)
        return "; ".join(leaves)
    msg = str(exc).strip()
    first_line = msg.splitlines()[0] if msg else ""
    return f"{type(exc).__name__}: {first_line}" if first_line else type(exc).__name__


@dataclass
class ToolInfo:
    name: str
    description: Optional[str]
    input_schema: Optional[Dict[str, Any]]
    # MCP's ``readOnlyHint`` annotation, when the upstream sets one. ``None``
    # means "the server said nothing" — which is NOT the same as "this tool
    # mutates", so callers that map this onto ``tool_registry.mutating`` must
    # decide what an unannotated tool means rather than reading None as False.
    read_only: Optional[bool] = None


@dataclass
class ToolCallResult:
    """Normalized tool call result.

    ``text`` is the concatenated text of all returned ``TextContent`` blocks
    (the common case for our connectors). ``data`` is the response's JSON —
    ``structuredContent`` when the upstream returns it, else ``text`` parsed
    as JSON, else None.

    ``structured_present`` and ``block_types`` exist for the error paths:
    "this tool returned nothing parseable" is unactionable without knowing
    what *did* arrive, and the alternative — reproducing the call by hand
    against the upstream — needs credentials the failing job has and the
    operator often does not.
    """

    text: str
    data: Optional[Any]
    is_error: bool
    structured_present: bool = False
    block_types: tuple[str, ...] = ()
    error_text: Optional[str] = None
    error_document: Optional[str] = None
    response_bytes: Optional[int] = None
    too_large: bool = False
    images: tuple["RawImage", ...] = ()
    image_omissions: tuple["ImageOmission", ...] = ()
    resource_text: str = ""


IMAGE_MAX_ENCODED_BYTES = 10_000_000
IMAGE_MAX_COUNT = 20
IMAGE_MAX_TOTAL_ENCODED_BYTES = 40_000_000


@dataclass(frozen=True)
class RawImage:
    mime_type: str
    data: str = field(repr=False)


@dataclass(frozen=True)
class ImageOmission:
    reason: str
    encoded_bytes: int


def _collect_images(content_blocks: List[Any]) -> tuple[tuple[RawImage, ...], tuple[ImageOmission, ...], int]:
    kept: List[RawImage] = []
    omitted: List[ImageOmission] = []
    received = 0
    kept_bytes = 0
    for block in content_blocks:
        if getattr(block, "type", None) != "image":
            continue
        data = getattr(block, "data", None)
        mime_type = getattr(block, "mime_type", None) or getattr(block, "mimeType", None)
        if not isinstance(data, str) or not isinstance(mime_type, str):
            omitted.append(ImageOmission("bad_base64", 0))
            continue
        encoded = len(data)
        received += encoded
        if encoded > IMAGE_MAX_ENCODED_BYTES:
            omitted.append(ImageOmission("too_large", encoded))
        elif len(kept) >= IMAGE_MAX_COUNT:
            omitted.append(ImageOmission("too_many", encoded))
        elif kept_bytes + encoded > IMAGE_MAX_TOTAL_ENCODED_BYTES:
            omitted.append(ImageOmission("call_total_exceeded", encoded))
        else:
            kept.append(RawImage(mime_type, data))
            kept_bytes += encoded
    return tuple(kept), tuple(omitted), received


def _lower_bound_over(value: Any, limit: int) -> Optional[int]:
    total = 0
    stack = [value]
    while stack:
        item = stack.pop()
        if isinstance(item, (str, bytes, bytearray)):
            total += len(item)
        elif isinstance(item, dict):
            total += len(item)
            if total <= limit:
                for key, child in item.items():
                    stack.append(key)
                    stack.append(child)
        elif isinstance(item, (list, tuple)):
            total += len(item)
            if total <= limit:
                stack.extend(item)
        else:
            total += 1
        if total > limit:
            return total
    return None


def response_size(text: str, structured: Optional[Any], limit: Optional[int] = None) -> int:
    if limit is not None and len(text) > limit:
        return len(text)
    size = len(text.encode("utf-8"))
    if structured is not None and limit is not None:
        over = _lower_bound_over(structured, limit)
        if over is not None:
            return max(size, over)
    if structured is not None:
        total = 0
        for chunk in json.JSONEncoder(default=str).iterencode(structured):
            total += len(chunk.encode("utf-8"))
            if limit is not None and total > limit:
                break
        size = max(size, total)
    return size


def _parse_json(text: str) -> Optional[Any]:
    try:
        return json.loads(text)
    except (json.JSONDecodeError, TypeError, ValueError):
        return None


def _to_call_result(
    content_blocks: List[Any],
    *,
    structured: Optional[Any] = None,
    is_error: bool = False,
    max_text_bytes: Optional[int] = None,
) -> ToolCallResult:
    """Reduce an MCP tool result to text + parsed JSON (best-effort).

    Three shapes count as "returned JSON", in priority order:

    1. ``structuredContent`` — the spec's own channel for machine-readable
       output. Authoritative even when the text also parses: a server may
       render a *summary* into the text while the structured half carries the
       full rows, so preferring the text could silently truncate.
    2. the concatenated text as one JSON document — the historical shape, and
       what most servers still do.
    3. one JSON document per block — valid JSON objects joined by ``\\n`` are
       not a valid document, so a per-block emitter parsed as nothing before.
       Only when EVERY non-empty block parses: one JSON block sitting next to
       a line of prose is not a table, and guessing which half is data would
       invent rows.
    """
    text_parts: List[str] = []
    resource_parts: List[str] = []
    block_types: List[str] = []
    for block in content_blocks:
        block_types.append(str(getattr(block, "type", None) or type(block).__name__))
        t = getattr(block, "text", None)
        if t is not None:
            text_parts.append(t)
            continue
        embedded = getattr(getattr(block, "resource", None), "text", None)
        if isinstance(embedded, str):
            resource_parts.append(embedded)
    text = "\n".join(text_parts)
    resource_text = "\n".join(resource_parts)
    images, image_omissions, image_bytes = _collect_images(content_blocks)

    size = (
        response_size(text, structured, max_text_bytes) + len(resource_text.encode("utf-8")) + image_bytes
        if max_text_bytes is not None
        else None
    )
    if size is not None and max_text_bytes is not None and size > max_text_bytes:
        return ToolCallResult(
            text="",
            data=None,
            is_error=is_error,
            structured_present=structured is not None,
            block_types=tuple(block_types),
            response_bytes=size,
            too_large=True,
        )

    data: Optional[Any] = None
    if structured is not None:
        data = structured
    elif text:
        data = _parse_json(text)
        if data is None and len(text_parts) > 1:
            per_block = [_parse_json(part) for part in text_parts]
            if all(item is not None for item in per_block):
                data = per_block

    return ToolCallResult(
        text=text,
        data=data,
        is_error=is_error,
        structured_present=structured is not None,
        block_types=tuple(block_types),
        response_bytes=size,
        images=images,
        image_omissions=image_omissions,
        resource_text=resource_text,
    )


#: Where a forwarded credential came from — recorded on the
#: ``mcp.passthrough_call`` audit row (never the value itself).
CREDENTIAL_ORIGINS = ("agent", "user", "shared", "env", "preview", "none")


class PerUserCredentialUnavailable(Exception):
    def __init__(self, source_id: str) -> None:
        super().__init__(f"the caller's own credential for MCP source {source_id} could not be read")
        self.source_id = source_id


class ReaderCredentialRequired(Exception):
    def __init__(self, source_id: str) -> None:
        super().__init__(f"the reader has no usable personal credential for MCP source {source_id}")
        self.source_id = source_id


def _lookup_secret_for_source(
    source: Dict[str, Any],
    *,
    caller_user_id: Optional[str] = None,
    caller_agent_id: Optional[str] = None,
) -> Optional[str]:
    """Return the upstream auth token for ``source``.

    Thin wrapper over :func:`resolve_source_credential`, which also reports
    where the value came from.
    """
    return resolve_source_credential(source, caller_user_id=caller_user_id, caller_agent_id=caller_agent_id)[0]


def resolve_source_credential(
    source: Dict[str, Any],
    *,
    caller_user_id: Optional[str] = None,
    caller_agent_id: Optional[str] = None,
) -> Tuple[Optional[str], str]:
    """Return ``(token, origin)`` for ``source``; ``origin`` is one of
    :data:`CREDENTIAL_ORIGINS`.

    **First rule — the agent's own credential.** When ``caller_agent_id`` is
    set and that agent holds an ``agent_credentials`` row for this source
    (``src.agent_credentials.agent_mcp_credential``), it is used regardless
    of the source's ``scope``: an agent acting under its own identity must
    never silently fall back to its owner's (§A of the autonomous coding
    agents design). No row — or a DuckDB-backed instance, where none can
    exist — and the chain below runs exactly as before.

    Otherwise precedence depends on ``source['scope']``:

    * ``scope='per_user'`` with a truthy ``caller_user_id`` (an identified,
      interactive caller): only the ``mcp_user_secrets`` row keyed on
      ``(source['id'], caller_user_id)`` is consulted (RFC #461 §4 per-user
      credential passthrough). If there is no such row, this returns
      ``None`` — it does NOT fall back to the shared vault or the env var.
      Fail closed: an identified caller must never borrow the shared
      credential on a per_user source.
    * ``scope='shared'``, or ``scope='per_user'`` with no ``caller_user_id``
      (the caller-less scheduled materialize path): ``mcp_secrets`` row
      keyed on ``source['id']`` (shared vault), else the env var named by
      ``source['auth_secret_env']`` (legacy POC path).

    Returns ``None`` if none yields a value — callers fall through to
    anonymous connect, matching ``auth_method='none'`` behavior.

    ``caller_user_id`` MUST stay ``None`` for scheduled materialize jobs —
    they have no calling user; per-user scope falls back to shared only in
    that caller-less path.
    """
    from src.wallet.access_classify import refuse_purchased_source

    refuse_purchased_source(source)
    source_id = source.get("id")
    scope = (source.get("scope") or "shared").lower()

    transient = source.get("_preview_secret")
    if transient:
        return transient, "preview"

    if source_id and caller_agent_id:
        # Fails closed: a credential the agent holds but that cannot be read
        # raises `AgentCredentialUnavailable` and the forward fails, rather
        # than the chain below handing the agent its owner's credential.
        from src.agent_credentials import agent_mcp_credential

        agent_value = agent_mcp_credential(caller_agent_id, source_id)
        if agent_value:
            return agent_value, "agent"

    if source_id:
        try:
            # Local import avoids dragging the vault module into the
            # connector's import surface — keeps stdio MCP startup fast
            # when no DB is around (tests, headless POC scripts).
            #
            # Route through the repo factory: per-user secrets live in the
            # active state backend (Postgres once migrated, #530). Reading them
            # off a raw always-DuckDB connection meant an analyst's own
            # credential was invisible at forward time on a PG instance, so the
            # call silently fell through to the shared/env path.
            from src.repositories import per_user_secrets_repo, shared_secrets_repo

            if scope == "per_user" and caller_user_id:
                try:
                    value = per_user_secrets_repo().get(source_id, caller_user_id)
                except Exception as exc:
                    logger.warning(
                        "per-user credential lookup failed for source %s — refusing the forward",
                        source_id,
                        exc_info=True,
                    )
                    raise PerUserCredentialUnavailable(source_id) from exc
                if value:
                    return value, "user"
                # Fail closed: an identified caller on a per_user source must
                # NOT borrow the shared credential (or the env-var one). Only
                # the caller-less materialize path (caller_user_id is None)
                # reaches the shared fallback below.
                return None, "none"
            # scope='shared', or per_user materialize (caller_user_id is None)
            value = shared_secrets_repo().get(source_id)
            if value:
                return value, "shared"
        except PerUserCredentialUnavailable:
            raise
        except Exception:
            # System DB unavailable (test fixtures, fresh setup before
            # migration) — silently fall through to the env-var path.
            pass

    if scope == "per_user" and caller_user_id:
        raise PerUserCredentialUnavailable(source_id or "")
    secret_env = source.get("auth_secret_env")
    if secret_env and secret_env in os.environ:
        return os.environ[secret_env], "env"
    return None, "none"


def credential_origin(
    source: Dict[str, Any],
    *,
    caller_user_id: Optional[str] = None,
    caller_agent_id: Optional[str] = None,
) -> str:
    """Which credential a forward of ``source`` for this caller rides on —
    one of :data:`CREDENTIAL_ORIGINS`, for the audit row. Never the value.

    Mirrors the forward's own decision: an HTTP/SSE source with
    ``auth_method`` none sends no credential at all (a stdio source can
    still inject one through ``auth_secret_env``); an ``oauth`` source rides
    the caller's own stored token.
    """
    from src.wallet.access_classify import refuse_purchased_source

    refuse_purchased_source(source)
    auth_method = (source.get("auth_method") or "").lower()
    transport = (source.get("transport") or "").lower()
    if auth_method == "oauth":
        from src.agent_credentials import AgentCredentialUnavailable

        try:
            if _agent_credential_for_oauth_source(source, caller_agent_id):
                return "agent"
        except AgentCredentialUnavailable:
            return "agent"
        source_id = source.get("id")
        if not source_id or not caller_user_id:
            return "none"
        try:
            from src.repositories import mcp_user_oauth_tokens_repo

            row = mcp_user_oauth_tokens_repo().get(source_id, caller_user_id)
            return "user" if row and not row.get("rejected_at") else "none"
        except Exception:
            return "none"
    if auth_method in ("", "none") and not (transport == "stdio" and source.get("auth_secret_env")):
        return "none"
    from src.agent_credentials import AgentCredentialUnavailable

    try:
        return resolve_source_credential(source, caller_user_id=caller_user_id, caller_agent_id=caller_agent_id)[1]
    except AgentCredentialUnavailable:
        # The agent's own (unreadable) credential — never the owner's.
        return "agent"
    except PerUserCredentialUnavailable:
        return "user"


def _build_http_headers(
    source: Dict[str, Any],
    *,
    caller_user_id: Optional[str] = None,
    caller_agent_id: Optional[str] = None,
) -> Dict[str, str]:
    """Build the Authorization header dict for an HTTP/SSE MCP source.

    Returns an empty dict for ``auth_method`` in {``None``, ``""``, ``none``}
    or when no secret is available from vault or env — the caller still
    attempts to connect anonymously, which matches the MCP spec for
    unauthenticated servers and is what the mock fixture does for local
    testing.

    When the source's ``scope`` is ``per_user`` and ``caller_user_id`` is
    provided, the lookup prefers the caller's ``mcp_user_secrets`` row
    before falling back to the shared vault — see
    ``_lookup_secret_for_source`` for the full precedence chain.
    """
    headers: Dict[str, str] = {}
    auth_method = (source.get("auth_method") or "").lower()
    if auth_method in ("", "none"):
        return headers
    token = _lookup_secret_for_source(source, caller_user_id=caller_user_id, caller_agent_id=caller_agent_id)
    if not token:
        return headers
    if auth_method == "bearer":
        headers["Authorization"] = f"Bearer {token}"
    elif auth_method == "basic":
        # token is expected to be "user:pass" — encode it here so operators
        # store the cleartext credential rather than its base64 form (less
        # surprising rotation).
        encoded = base64.b64encode(token.encode("utf-8")).decode("ascii")
        headers["Authorization"] = f"Basic {encoded}"
    return headers


# ---------------------------------------------------------------------------
# OAuth token resolution + refresh (2026-07-30 outbound MCP OAuth spec §4)
#
# ``auth_method='oauth'`` sources are ALWAYS ``scope='per_user'`` (enforced
# at ``MCPSourceRepository.upsert()``), so the token lookup below has no
# shared-vault fallback at all — an identified caller with no stored row
# gets no token, and the caller-less materialize path (``caller_user_id`` is
# ``None``) gets no token either (spec: "the caller-less scheduled path gets
# no token", stricter than the secret-vault per_user path which still lets
# materialize borrow the shared vault).
# ---------------------------------------------------------------------------

#: Refresh once the stored access token is within this many seconds of
#: ``expires_at`` (or already expired).
_OAUTH_REFRESH_SKEW_SECONDS = 60
#: Headroom added to the token-endpoint timeout to get the coordination-lease
#: TTL for the cross-process refresh single-flight. The lease must comfortably
#: OUTLIVE the call it protects plus the persist that follows: at TTL ==
#: timeout the lease can expire while the holder is still waiting on a slow
#: AS, the next process wins it, re-reads the row, still sees the un-rotated
#: refresh token and replays it — the exact reuse an AS with replay detection
#: answers by revoking the user's whole grant (Devin Review on #1124). Kept as
#: a margin rather than an absolute so it tracks the timeout automatically;
#: see _oauth_refresh_lease_ttl_s().
_OAUTH_REFRESH_LEASE_MARGIN_S = 60


def _oauth_refresh_lease_ttl_s() -> int:
    """Lease TTL derived from the OAuth HTTP client's own timeout.

    Read at call time, not import time: ``connectors.mcp.oauth_client``
    imports ``exc_summary`` from THIS module, so a module-level import here
    would be circular.
    """
    from connectors.mcp.oauth_client import DEFAULT_TIMEOUT_SEC

    return int(DEFAULT_TIMEOUT_SEC) + _OAUTH_REFRESH_LEASE_MARGIN_S


#: In-process single-flight: one ``asyncio.Lock`` per (event loop,
#: source_id, user_id), created lazily. Guards concurrent coroutines in
#: THIS process from each independently refreshing the same pair. The
#: coordination-backend lease (below) extends that across processes ONLY
#: when a shared backend (e.g. redis) is configured — the default
#: ``memory`` backend is process-local, so role-split deployments without
#: one fall back to the under-lease re-read for correctness: the loser's
#: replayed-refresh-token hazard is removed by re-reading the row after
#: the lease/lock is won, not by the lease itself.
_OAUTH_REFRESH_LOCKS: Dict[Tuple[int, str, str], Tuple[Any, asyncio.Lock]] = {}
_OAUTH_REFRESH_LOCKS_GUARD = threading.Lock()


def _get_oauth_refresh_lock(source_id: str, user_id: str) -> asyncio.Lock:
    # Keyed by the RUNNING EVENT LOOP as well: an asyncio.Lock is bound to
    # the loop it was created under, and the sync wrappers (call_tool /
    # list_tools) spin a fresh loop per asyncio.run() — a lock cached from a
    # previous loop would raise "attached to a different loop" on the second
    # renewal in the same process (Devin Review on #1124). Dead loops' locks
    # are dropped lazily.
    loop = asyncio.get_running_loop()
    key = (id(loop), source_id, user_id)
    with _OAUTH_REFRESH_LOCKS_GUARD:
        for stale_key, (stale_loop, _) in list(_OAUTH_REFRESH_LOCKS.items()):
            if stale_loop.is_closed():
                del _OAUTH_REFRESH_LOCKS[stale_key]
        entry = _OAUTH_REFRESH_LOCKS.get(key)
        if entry is None or entry[0] is not loop:
            entry = (loop, asyncio.Lock())
            _OAUTH_REFRESH_LOCKS[key] = entry
        return entry[1]


#: Seconds a (source, user) pair is left alone after a refresh attempt failed
#: for a reason that is not the user's fault (a wedged or erroring AS, a
#: network fault). Design spec §4: "repeated failures back off (no hot refresh
#: loop against a broken AS)".
_OAUTH_REFRESH_COOLDOWN_S = 60.0

#: (source_id, user_id) -> monotonic deadline before which no refresh is
#: re-attempted. Process-local on purpose: the cost this bounds is one process
#: re-attempting on EVERY forwarded call, which is the hot loop. N replicas
#: therefore make at most N attempts per window rather than one per request —
#: bounded, where it was previously unbounded. A cross-process cap would need
#: shared state on the failure path, which is exactly the path where the
#: coordination backend may itself be the thing that is down.
_OAUTH_REFRESH_COOLDOWN: Dict[Tuple[str, str], float] = {}


def _refresh_in_cooldown(source_id: str, user_id: str) -> bool:
    with _OAUTH_REFRESH_LOCKS_GUARD:
        until = _OAUTH_REFRESH_COOLDOWN.get((source_id, user_id))
        if until is None:
            return False
        if time.monotonic() >= until:
            del _OAUTH_REFRESH_COOLDOWN[(source_id, user_id)]
            return False
        return True


def _start_refresh_cooldown(source_id: str, user_id: str) -> None:
    with _OAUTH_REFRESH_LOCKS_GUARD:
        _OAUTH_REFRESH_COOLDOWN[(source_id, user_id)] = time.monotonic() + _OAUTH_REFRESH_COOLDOWN_S


def reset_oauth_refresh_locks_for_tests() -> None:
    """Test-only: drop every cached in-process lock between tests."""
    with _OAUTH_REFRESH_LOCKS_GUARD:
        _OAUTH_REFRESH_LOCKS.clear()
        _OAUTH_REFRESH_COOLDOWN.clear()


def _needs_refresh(row: Dict[str, Any], *, skew_seconds: int = _OAUTH_REFRESH_SKEW_SECONDS) -> bool:
    """True iff ``row['expires_at']`` is within the effective skew of now (or
    already past). ``expires_at is None`` means "non-expiring / unknown" —
    never refresh proactively for those.

    The skew is CLAMPED to half the token's own lifetime. A fixed 60s window
    assumes tokens live a good deal longer than that; against an AS issuing
    short-lived ones (``expires_in`` of 60, or 0) the row written by a
    successful refresh is instantly "due" again, so every forwarded call makes
    another token-endpoint round trip — a hot loop the failure cooldown does
    not cover, because nothing here is failing. Clamping keeps the early
    refresh proportional: half the lifetime is still ample headroom, and it
    can never be the whole of it (Devin Review on #1124).
    """
    expires_at = row.get("expires_at")
    if expires_at is None:
        return False
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    issued_at = row.get("updated_at")
    if issued_at is not None:
        if issued_at.tzinfo is None:
            issued_at = issued_at.replace(tzinfo=timezone.utc)
        lifetime = (expires_at - issued_at).total_seconds()
        if lifetime > 0:
            skew_seconds = min(skew_seconds, lifetime / 2)
    return (expires_at - datetime.now(timezone.utc)).total_seconds() <= skew_seconds


def _expiry_after_refresh(row: Dict[str, Any], expires_in: Optional[int]) -> Optional[datetime]:
    """Absolute expiry to store for a just-refreshed token.

    ``expires_in`` is RECOMMENDED, not required (RFC 6749 §5.1), so a refresh
    response may carry none even when the original grant did. Writing ``None``
    over a known expiry is not a small loss of precision — it is terminal:
    :func:`_needs_refresh` reads ``expires_at IS NULL`` as "non-expiring, never
    refresh proactively" and ``_oauth_credential_missing`` reads it as
    "connected", so nothing refreshes the token again and nothing prompts the
    user to re-connect. There is no 401-triggered refresh, so once the access
    token actually lapses the source returns opaque upstream 401s forever
    (Devin Review on #1124).

    So when the AS omits it we carry the previously observed lifetime forward —
    the interval between the last write and the expiry it set. That is an
    estimate, but a self-correcting one: the next response that does carry
    ``expires_in`` replaces it, and being early merely costs one extra refresh
    whereas being absent costs the connection. With no prior expiry to learn
    from, ``None`` is the honest answer and matches the original grant.
    """
    now = datetime.now(timezone.utc)
    if expires_in is not None:
        return now + timedelta(seconds=expires_in)

    prior_expiry, prior_written = row.get("expires_at"), row.get("updated_at")
    if prior_expiry is None or prior_written is None:
        return None
    if prior_expiry.tzinfo is None:
        prior_expiry = prior_expiry.replace(tzinfo=timezone.utc)
    if prior_written.tzinfo is None:
        prior_written = prior_written.replace(tzinfo=timezone.utc)
    lifetime = (prior_expiry - prior_written).total_seconds()
    if lifetime <= 0:
        # Clock skew, or a row written after its own expiry. Nothing to learn.
        return None
    return now + timedelta(seconds=lifetime)


async def _refresh_oauth_token_with_lease(
    source_id: str,
    user_id: str,
    *,
    holder_id: str,
) -> Optional[str]:
    """Coordination-lease-gated refresh — the cross-process half of the
    single-flight (see the module docstring above). Re-reads the row AFTER
    acquiring the lease (another process may have refreshed it while we
    waited), refreshes only if still needed, persists the rotated token set
    atomically, and deletes the row on ``invalid_grant`` (forces
    re-connect). Returns the (possibly just-refreshed) access token, or
    ``None`` when the row is gone (missing, or just deleted for
    ``invalid_grant``).

    Deliberately takes no ``source`` dict / in-process lock — this is the
    seam ``tests/test_mcp_client_oauth.py``'s two-process race test drives
    directly with two distinct ``holder_id``s, bypassing the in-process
    lock entirely (which real separate OS processes never share) to prove
    the LEASE alone is what caps concurrent refreshes at one.
    """
    from app.coordination.base import CoordinationUnavailable
    from app.coordination.factory import coordination
    from src.repositories import mcp_source_oauth_clients_repo, mcp_user_oauth_tokens_repo

    try:
        tokens_repo = mcp_user_oauth_tokens_repo()
        row = tokens_repo.get(source_id, user_id)
    except Exception as exc:
        raise PerUserCredentialUnavailable(source_id) from exc
    if row is None or row.get("rejected_at"):
        return None
    if not _needs_refresh(row):
        return row["access_token"]
    refresh_token = row.get("refresh_token")
    if not refresh_token:
        # No refresh token on file — nothing we can do; hand back the
        # (possibly expired) access token and let the upstream reject it.
        return row["access_token"]
    if _refresh_in_cooldown(source_id, user_id):
        # A recent attempt failed against the AS. Retrying on the very next
        # forward turns a broken authorization server into a hot loop driven
        # by user traffic — the lease serializes those attempts but does not
        # rate-limit them. Hand back the stale token; the upstream rejecting
        # it is the same outcome a failed refresh produces anyway.
        return row["access_token"]

    client_row = mcp_source_oauth_clients_repo().get(source_id)
    if client_row is None:
        return row["access_token"]

    lease_name = f"mcp_oauth_refresh:{source_id}:{user_id}"
    try:
        # A real coordination backend (redis) makes this a network round-trip,
        # and this runs on the request event loop — inline, a slow or wedged
        # backend stalls every other request the process is serving. Off-loaded
        # exactly as app/chat/manager.py does for the same call (invariant
        # sweep on #1124).
        acquired = await asyncio.to_thread(
            coordination().lease_acquire, lease_name, holder_id, ttl_s=_oauth_refresh_lease_ttl_s()
        )
    except CoordinationUnavailable:
        # Fail OPEN: a down coordination backend must not wedge every MCP
        # call on an oauth source — proceed unserialized (the in-process
        # lock still protects same-process callers).
        acquired = True

    if not acquired:
        # Another process holds the lease and is refreshing right now.
        # Poll briefly for the winner's write to land instead of instantly
        # handing back the stale token (which would surface as an opaque
        # upstream 401 — Devin Review on #1124); never double-refresh.
        fresh = None
        for _ in range(10):
            await asyncio.sleep(0.2)
            fresh = tokens_repo.get(source_id, user_id)
            if fresh is None or not _needs_refresh(fresh):
                break
        return fresh["access_token"] if fresh and not fresh.get("rejected_at") else None

    try:
        from app.secrets_vault import VaultKeyNotConfiguredError
        from connectors.mcp.google_oauth import client_secret_for
        from connectors.mcp.oauth_client import (
            OAuthTokenError,
            build_oauth_http_client,
            is_invalid_grant_error,
            refresh_access_token,
        )

        # Re-read UNDER the lease: the row snapshot above predates winning
        # the exclusive turn, so a concurrent process may have already
        # rotated the refresh token. Replaying the superseded one would
        # trip refresh-token-reuse detection at the AS and could revoke the
        # whole grant — silently disconnecting the user (Devin Review on
        # #1124). If the winner-before-us already refreshed, just use it.
        row = tokens_repo.get(source_id, user_id)
        if row is None or row.get("rejected_at"):
            return None
        if not _needs_refresh(row):
            return row["access_token"]
        refresh_token = row.get("refresh_token")
        if not refresh_token:
            return row["access_token"]

        try:
            async with build_oauth_http_client() as http_client:
                token_set = await refresh_access_token(
                    token_endpoint=client_row["token_endpoint"],
                    client_id=client_row["client_id"],
                    client_secret=client_secret_for(client_row),
                    refresh_token=refresh_token,
                    client=http_client,
                )
        except OAuthTokenError as exc:
            if is_invalid_grant_error(exc):
                if not await asyncio.to_thread(tokens_repo.mark_rejected, source_id, user_id):
                    await asyncio.to_thread(tokens_repo.delete, source_id, user_id)
                logger.warning(
                    "mcp oauth refresh invalid_grant for source=%s user=%s; sign-in marked rejected, re-connect required",
                    source_id,
                    user_id,
                )
                return None
            _start_refresh_cooldown(source_id, user_id)
            logger.warning(
                "mcp oauth refresh failed for source=%s user=%s: %s (backing off %.0fs)",
                source_id,
                user_id,
                exc_summary(exc),
                _OAUTH_REFRESH_COOLDOWN_S,
            )
            return row["access_token"]
        except Exception as exc:
            # Anything the token call can raise that ISN'T an OAuthTokenError.
            # httpx faults are already wrapped, but the SSRF-guard transport
            # raises SSRFRejected — a plain Exception — so a token endpoint that
            # later resolves to a blocked address (DNS change, rebind attempt)
            # used to escape here, fail the whole MCP forward, and skip the
            # cooldown: every subsequent call retried immediately, which is the
            # hot loop the cooldown exists to prevent (Devin Review on #1124).
            # Treated exactly like a non-invalid_grant AS error: back off, hand
            # back the stale token, let the upstream reject it.
            _start_refresh_cooldown(source_id, user_id)
            logger.warning(
                "mcp oauth refresh errored for source=%s user=%s: %s (backing off %.0fs)",
                source_id,
                user_id,
                exc_summary(exc),
                _OAUTH_REFRESH_COOLDOWN_S,
            )
            return row["access_token"]

        expires_at = _expiry_after_refresh(row, token_set.expires_in)
        # Rotated refresh tokens are persisted atomically with the new
        # access token — a single upsert, one row write.
        try:
            tokens_repo.upsert(
                source_id,
                user_id,
                token_set.access_token,
                refresh_token=token_set.refresh_token or refresh_token,
                expires_at=expires_at,
                scopes=token_set.scopes or row.get("scopes"),
            )
        except VaultKeyNotConfiguredError:
            # The vault key went away between connect and this refresh, so
            # the freshly-issued pair cannot be written. Upstream may have
            # ROTATED the refresh token, in which case the stored one is now
            # dead and the user is stranded until they reconnect — say so
            # loudly instead of failing silently at the call seam. Returning
            # the new access token still fails closed: nothing stale or
            # borrowed is forwarded, and it is only usable until it expires
            # (RBAC review on #1124).
            logger.error(
                "mcp oauth refresh succeeded for source=%s user=%s but the vault key is "
                "unavailable, so the new token pair was NOT persisted; if upstream rotated "
                "the refresh token the stored one is now stale and the user must reconnect "
                "once AGNES_VAULT_KEY is restored",
                source_id,
                user_id,
            )
        return token_set.access_token
    finally:
        try:
            await asyncio.to_thread(coordination().lease_release, lease_name, holder_id)
        except CoordinationUnavailable:
            pass


async def _resolve_oauth_access_token(
    source: Dict[str, Any],
    caller_user_id: Optional[str],
) -> Optional[str]:
    """Resolve (and refresh if needed) the caller's OAuth access token for
    an ``auth_method='oauth'`` source. Fail-closed, no shared fallback."""
    source_id = source.get("id")
    if not source_id or not caller_user_id:
        return None
    from src.repositories import mcp_user_oauth_tokens_repo

    try:
        row = mcp_user_oauth_tokens_repo().get(source_id, caller_user_id)
    except Exception as exc:
        raise PerUserCredentialUnavailable(source_id) from exc
    if row is None or row.get("rejected_at"):
        return None
    if not _needs_refresh(row):
        return row["access_token"]

    from app.coordination.leases import default_holder_id

    lock = _get_oauth_refresh_lock(source_id, caller_user_id)
    async with lock:
        return await _refresh_oauth_token_with_lease(
            source_id,
            caller_user_id,
            holder_id=default_holder_id(),
        )


def _agent_credential_for_oauth_source(source: Dict[str, Any], caller_agent_id: Optional[str]) -> Optional[str]:
    """The agent's own credential for an ``oauth`` source, or ``None`` when
    it holds none.

    The first rule of :func:`resolve_source_credential` holds on this branch
    too: an agent with its own credential for the source rides THAT — as a
    bearer token — never its owner's OAuth token, even when the source was
    switched to ``auth_method='oauth'`` after the credential was stored. An
    unreadable one raises ``AgentCredentialUnavailable`` (fail closed).
    """
    source_id = source.get("id")
    if not source_id or not caller_agent_id:
        return None
    from src.agent_credentials import agent_mcp_credential

    return agent_mcp_credential(caller_agent_id, source_id)


async def _resolve_http_headers_async(
    source: Dict[str, Any],
    *,
    caller_user_id: Optional[str] = None,
    caller_agent_id: Optional[str] = None,
) -> Dict[str, str]:
    """Async superset of :func:`_build_http_headers` — adds the
    ``auth_method='oauth'`` branch (token resolution needs I/O to refresh);
    every other auth method delegates unchanged to the sync helper."""
    auth_method = (source.get("auth_method") or "").lower()
    if auth_method == "oauth":
        agent_token = _agent_credential_for_oauth_source(source, caller_agent_id)
        if agent_token:
            return {"Authorization": f"Bearer {agent_token}"}
        token = await _resolve_oauth_access_token(source, caller_user_id)
        return {"Authorization": f"Bearer {token}"} if token else {}
    return _build_http_headers(source, caller_user_id=caller_user_id, caller_agent_id=caller_agent_id)


def _single_leaf(exc: BaseException) -> Optional[BaseException]:
    if not isinstance(exc, BaseExceptionGroup):
        return exc
    leaves = [leaf for leaf in (_single_leaf(e) for e in exc.exceptions) if leaf is not None]
    real = [leaf for leaf in leaves if not isinstance(leaf, anyio.get_cancelled_exc_class())]
    return real[0] if len(real) == 1 else None


class _CallerAbort(Exception):
    def __init__(self, original: BaseException) -> None:
        super().__init__(type(original).__name__)
        self.original = original


def _contained_outcome(exc: BaseException, failure: Optional[BaseException]) -> BaseException:
    from src.wallet.access_network import DestinationRefused, ResponseTooLarge, UpstreamFailure, UpstreamRpcError

    if isinstance(exc, (anyio.get_cancelled_exc_class(), KeyboardInterrupt, SystemExit, GeneratorExit)):
        return exc
    if failure is not None:
        return failure
    leaf = _single_leaf(exc)
    if isinstance(
        leaf, (_CallerAbort, DestinationRefused, ResponseTooLarge, TimeoutError, UpstreamFailure, UpstreamRpcError)
    ):
        return leaf
    return UpstreamFailure(type(leaf if leaf is not None else exc).__name__)


class _PinnedClientSession(BoundedClientSession):
    async def validate_tool_result(self, name: str, result: Any) -> None:
        return None


def _detach_upstream_failure(exc: BaseException) -> None:
    from src.wallet.access_network import UpstreamFailure, UpstreamRpcError

    if isinstance(exc, (UpstreamFailure, UpstreamRpcError)):
        exc.__context__ = None
        exc.__cause__ = None
        exc.__suppress_context__ = True


def _pinned_allowlist() -> frozenset[str]:
    from src.wallet.access_adapters import ADAPTERS

    return frozenset(name for adapter in ADAPTERS.values() for name in adapter.upstream_names)


def _pinned_rpc_failure(code: int, message: str) -> Exception:
    from mcp.types import CONNECTION_CLOSED, REQUEST_TIMEOUT

    from src.wallet.access_network import UpstreamFailure, UpstreamRpcError

    if code == REQUEST_TIMEOUT:
        return TimeoutError()
    if code == CONNECTION_CLOSED:
        return UpstreamFailure("MCPError")
    return UpstreamRpcError(code, message)


@asynccontextmanager
async def _open_pinned_session(
    pinned: PinnedConnection, inner: Optional[httpx2.AsyncBaseTransport]
) -> AsyncIterator[ClientSession]:
    from src.wallet.access_network import access_deadline, credential_scope, pinned_http_client_factory

    factory = pinned_http_client_factory(pinned, inner=inner)
    deadline = min(access_deadline("access_call_timeout_seconds"), pinned.timeout_s)
    outcome: Optional[BaseException] = None
    with credential_scope([pinned.token]):
        try:
            with anyio.fail_after(deadline), anyio.CancelScope() as cancel_scope:
                factory.on_refused = cancel_scope.cancel
                async with (
                    factory(headers={"Authorization": f"Bearer {pinned.token}"}) as http_client,
                    streamable_http_client(pinned.endpoint, http_client=http_client, max_sse_event_size=None) as (
                        read,
                        write,
                    ),
                    _PinnedClientSession(read, write) as session,
                ):
                    await session.initialize()
                    yield session
        except BaseException as exc:
            outcome = _contained_outcome(exc, factory.failure)
            if outcome is exc:
                raise
        else:
            outcome = factory.failure
    if outcome is not None:
        raise outcome


_MIN_SCRUBBED_LENGTH = 4
TOOL_ERROR_TEXT_LIMIT = 300


def _normalize_result(result: Any, secrets: List[str], max_text_bytes: Optional[int]) -> "ToolCallResult":
    outcome = _to_call_result(
        result.content,
        structured=result.structured_content,
        is_error=bool(result.is_error),
        max_text_bytes=max_text_bytes,
    )
    if outcome.is_error and not outcome.too_large:
        outcome.error_text = _scrubbed_error_text(outcome.text, secrets)
        outcome.error_document = _scrubbed_error_document(outcome, secrets)
    return outcome


def _scrubbed_error_text(text: str, secrets: List[str]) -> str:
    from src.redaction import scrub

    return scrub(text, secrets, limit=TOOL_ERROR_TEXT_LIMIT)


def _scrubbed_error_document(outcome: "ToolCallResult", secrets: List[str]) -> str:
    from src.redaction import scrub

    document = outcome.text if outcome.data is None else json.dumps(outcome.data, default=str)
    return scrub(document, secrets, limit=len(document) * 4 + 1024)


@dataclass
class _Probe:
    phase: str = "local"
    secrets: List[str] = field(default_factory=list)
    session: Any = None
    http_status: Optional[int] = None
    retry_after: Optional[str] = None
    resolving_credential: bool = False
    started_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    credential_at: Optional[datetime] = None

    async def on_response(self, response: httpx2.Response) -> None:
        if response.request.method != "POST":
            return
        self.retry_after = response.headers.get("Retry-After") if response.status_code == 429 else None
        if response.status_code >= 400:
            self.http_status = response.status_code

    def effective_phase(self) -> str:
        if self.phase == "call" and getattr(self.session, "reply_received", False):
            return "response"
        return self.phase

    def remember_headers(self, headers: Dict[str, str]) -> None:
        for value in headers.values():
            self.secrets.append(value)
            _scheme, _, credential = value.partition(" ")
            if credential:
                self.secrets.append(credential)


def _credential_holder(
    source: Dict[str, Any], caller_user_id: Optional[str], caller_agent_id: Optional[str]
) -> Optional[str]:
    from src.agent_credentials import AgentCredentialUnavailable

    try:
        origin = credential_origin(source, caller_user_id=caller_user_id, caller_agent_id=caller_agent_id)
    except AgentCredentialUnavailable:
        return "agent"
    except Exception:  # noqa: BLE001
        return None
    if origin in ("user", "agent"):
        return origin
    per_user = (source.get("scope") or "shared").lower() == "per_user"
    return "user" if origin == "none" and (per_user or (source.get("auth_method") or "").lower() == "oauth") else None


_REJECT_AFTER_FRESH_TOKEN = timedelta(minutes=2)


def _reject_stored_oauth_sign_in(
    source: Dict[str, Any],
    caller_user_id: Optional[str],
    caller_agent_id: Optional[str],
    credential_resolved_at: datetime,
) -> bool:
    source_id = source.get("id")
    if not source_id or not caller_user_id or (source.get("auth_method") or "").lower() != "oauth":
        return False
    try:
        if credential_origin(source, caller_user_id=caller_user_id, caller_agent_id=caller_agent_id) != "user":
            return False
        from src.repositories import mcp_user_oauth_tokens_repo

        repo = mcp_user_oauth_tokens_repo()
        row = repo.get(source_id, caller_user_id)
        if row is None:
            return False
        written = row.get("updated_at")
        if written is not None and written.tzinfo is None:
            written = written.replace(tzinfo=timezone.utc)
        if written is not None and written > credential_resolved_at:
            return False
        if written is not None and credential_resolved_at - written <= _REJECT_AFTER_FRESH_TOKEN:
            return True
        if row.get("refresh_token"):
            repo.mark_expired(source_id, caller_user_id, written_before=credential_resolved_at)
        else:
            repo.mark_rejected(source_id, caller_user_id, written_before=credential_resolved_at)
    except Exception:  # noqa: BLE001
        logger.warning("could not record the rejected sign-in for source=%s", source_id, exc_info=True)
    return False


async def _observe_failure(
    source: Dict[str, Any],
    probe: _Probe,
    exc: BaseException,
    *,
    caller_user_id: Optional[str],
    caller_agent_id: Optional[str],
    pinned: Optional[PinnedConnection],
) -> None:
    from src import mcp_source_health

    personal = False
    agent_held = False
    fresh_refused = False
    if pinned is None and (probe.http_status in (401, 403) or mcp_source_health.is_auth_failure(exc)):
        holder = await asyncio.to_thread(_credential_holder, source, caller_user_id, caller_agent_id)
        personal, agent_held = holder is not None, holder == "agent"
        if personal and not agent_held and (probe.http_status or mcp_source_health.http_status_of(exc)) == 401:
            fresh_refused = await asyncio.to_thread(
                _reject_stored_oauth_sign_in,
                source,
                caller_user_id,
                caller_agent_id,
                probe.credential_at or probe.started_at,
            )
    diag = mcp_source_health.diagnose(
        exc,
        probe.effective_phase(),
        probe.secrets,
        personal_credential=personal,
        agent_credential=agent_held,
        fresh_credential_refused=fresh_refused,
        http_status=probe.http_status,
        credential_failure=probe.resolving_credential,
        retry_after=mcp_source_health.parse_retry_after(probe.retry_after),
    )
    if diag is None:
        return
    try:
        exc.mcp_diagnosis = diag  # type: ignore[attr-defined]
    except AttributeError:
        pass
    mcp_source_health.record_observation(
        source.get("id"), _source_fingerprint(source, pinned), diag.outcome, diag, started_at=probe.started_at
    )


def _observe_success(source: Dict[str, Any], probe: _Probe, pinned: Optional[PinnedConnection]) -> None:
    from src import mcp_source_health

    mcp_source_health.record_observation(
        source.get("id"),
        _source_fingerprint(source, pinned),
        mcp_source_health.REACHABLE,
        started_at=probe.started_at,
    )


def _capture_instructions(source: Dict[str, Any], session: Any, pinned: Optional[PinnedConnection]) -> None:
    if pinned is not None:
        return
    from src import mcp_source_instructions

    try:
        mcp_source_instructions.capture(source.get("id"), getattr(session, "initialize_result", None))
    except Exception:  # noqa: BLE001
        logger.warning("could not capture the instructions of mcp source %s", source.get("id"), exc_info=True)


def _source_fingerprint(source: Dict[str, Any], pinned: Optional[PinnedConnection]) -> Optional[str]:
    if pinned is not None:
        return None
    from src.mcp_source_health import fingerprint

    return fingerprint(source)


def _reuse_slot(
    source: Dict[str, Any], url: str, caller_user_id: Optional[str], caller_agent_id: Optional[str]
) -> Tuple[Any, ...]:
    from src.mcp_source_health import fingerprint

    return (source.get("id"), fingerprint(source), url, caller_user_id, caller_agent_id)


def _credential_generation(headers: Dict[str, str]) -> str:
    material = json.dumps(sorted(headers.items()), separators=(",", ":"))
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


@asynccontextmanager
async def _open_remote(transport: str, url: str, headers: Dict[str, str], probe: Any) -> AsyncIterator[ClientSession]:
    probe.phase = "connect"
    if transport == "http":
        async with (
            httpx2.AsyncClient(
                headers=headers or None,
                timeout=_STREAMABLE_HTTP_TIMEOUT,
                event_hooks={"response": [probe.on_response]},
            ) as http_client,
            streamable_http_client(url, http_client=http_client, max_sse_event_size=None) as (read, write),
            BoundedClientSession(read, write) as session,
        ):
            probe.phase = "handshake"
            await session.initialize()
            yield session
        return
    async with sse_client(url, headers=headers or None) as (read, write):
        async with BoundedClientSession(read, write) as session:
            probe.phase = "handshake"
            await session.initialize()
            yield session


@asynccontextmanager
async def _open_session(
    source: Dict[str, Any],
    *,
    caller_user_id: Optional[str] = None,
    caller_agent_id: Optional[str] = None,
    pinned: Optional[PinnedConnection] = None,
    inner: Optional[httpx2.AsyncBaseTransport] = None,
    probe: Optional[_Probe] = None,
    reader_credential_only: bool = False,
    sessions: Optional[RunSessions] = None,
) -> AsyncIterator[ClientSession]:
    """Open an MCP session for the given source row (see mcp_sources schema).

    ``caller_user_id`` is propagated through to the secret lookup so
    sources with ``scope='per_user'`` resolve the analyst's own token.
    ``reader_credential_only`` ignores any agent credential and refuses to
    connect without the caller's own personal credential.
    """
    probe = probe if probe is not None else _Probe()
    if reader_credential_only:
        caller_agent_id = None
        if not caller_user_id:
            raise ReaderCredentialRequired(str(source.get("id") or ""))
    if pinned is not None:
        probe.secrets.append(pinned.token)
        probe.phase = "handshake"
        async with _open_pinned_session(pinned, inner) as pinned_session:
            yield pinned_session
        return

    from src.wallet.access_classify import refuse_purchased_source

    await asyncio.to_thread(refuse_purchased_source, source)
    transport = (source.get("transport") or "").lower()

    if transport == "stdio":
        command = source["command"]
        args = source.get("args") or []
        # ``args`` may already be a list (after repo decode) or a JSON string
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except (json.JSONDecodeError, TypeError):
                args = []

        # Per-source non-secret env (e.g. CRM_API_URL) is the base; the
        # auth_secret_env secret overlays it (takes precedence).
        env_extra: Dict[str, str] = dict(source.get("env") or {})
        probe.secrets.extend(str(v) for v in env_extra.values() if v and len(str(v)) >= _MIN_SCRUBBED_LENGTH)
        secret_env = source.get("auth_secret_env")
        if secret_env:
            # Vault first, env-var second — same precedence as the HTTP
            # path so an admin who migrated a source from env-var to
            # vault doesn't have to keep both populated. The vault path
            # writes the decrypted value under the original env-var
            # name the upstream MCP server expects, so the subprocess
            # contract stays unchanged.
            token = _lookup_secret_for_source(source, caller_user_id=caller_user_id, caller_agent_id=caller_agent_id)
            if token:
                env_extra[secret_env] = token
                probe.secrets.append(token)
            elif reader_credential_only:
                raise ReaderCredentialRequired(str(source.get("id") or ""))
        elif reader_credential_only:
            raise ReaderCredentialRequired(str(source.get("id") or ""))

        params = StdioServerParameters(command=command, args=list(args), env=env_extra or None)
        # Reuse a warm subprocess when one matches this exact launch spec.
        # The upstream's own import tree, not our launcher, is what costs ~6s
        # per call — see connectors/mcp/session_pool.py for the measurement and
        # for why the pool key includes the resolved secret.
        from connectors.mcp import session_pool

        schemas = tool_schema_namespace(
            ("stdio", source.get("id"), session_pool.spec_key(params), caller_user_id, caller_agent_id)
        )
        if session_pool.pool_enabled():
            # A per_user source must never share a warm process between two
            # users: resolved credentials are not proof of identity (two
            # users with no stored secret — or an identical value — build
            # the same launch spec), and the upstream process can retain
            # per-session state. Salting the pool key with the caller makes
            # the isolation structural. The caller-less scheduled path
            # (materialize, ``caller_user_id=None``) is a single identity
            # and stays unsalted.
            key_salt = ""
            if caller_agent_id:
                # A call made for an agent may ride the agent's OWN
                # credential (agent_credentials), which is its identity:
                # never share a warm process with its owner or another agent.
                # Salted whenever an agent is present, not only when a
                # credential resolved — costs a little reuse, never isolation.
                key_salt = f"agent:{caller_agent_id}"
            elif (source.get("scope") or "shared").lower() == "per_user" and caller_user_id:
                key_salt = f"user:{caller_user_id}"
            probe.phase = "connect"
            async with session_pool.get_pool().acquire(params, key_salt=key_salt) as session:
                with schemas:
                    yield session
            return
        probe.phase = "connect"
        async with stdio_client(params) as (read, write):
            async with BoundedClientSession(read, write) as session:
                probe.phase = "handshake"
                await session.initialize()
                with schemas:
                    yield session
        return

    if transport in ("http", "sse"):
        url = source.get("url")
        if not url:
            raise ValueError(f"{transport!r} transport requires 'url'")
        from app.api.mcp_policy import enforce_source_url_runtime_policy

        enforce_source_url_runtime_policy(source)
        probe.resolving_credential = True
        with mcp_call_timings.step("credential_ms"):
            headers = await _resolve_http_headers_async(
                source, caller_user_id=caller_user_id, caller_agent_id=caller_agent_id
            )
        probe.resolving_credential = False
        probe.credential_at = datetime.now(timezone.utc)
        if reader_credential_only and not headers:
            raise ReaderCredentialRequired(str(source.get("id") or ""))
        probe.remember_headers(headers)
        slot = _reuse_slot(source, url, caller_user_id, caller_agent_id)
        generation = _credential_generation(headers)

        if sessions is not None:
            async with sessions.checkout(
                slot,
                generation,
                lambda relay: _open_remote(transport, url, headers, relay),
                probe,
            ) as reused:
                with tool_schema_namespace((transport, slot, generation)):
                    yield reused
            return
        mcp_call_timings.flag("session_new", 1)
        async with _open_remote(transport, url, headers, probe) as session:
            with tool_schema_namespace((transport, slot, generation)):
                yield session
        return

    raise NotImplementedError(f"transport {transport!r} not supported (expected stdio | http | sse)")


async def list_tools_async(
    source: Dict[str, Any],
    *,
    caller_user_id: Optional[str] = None,
    caller_agent_id: Optional[str] = None,
    pinned: Optional[PinnedConnection] = None,
    inner: Optional[httpx2.AsyncBaseTransport] = None,
) -> List[ToolInfo]:
    """List the upstream's tools.

    ``caller_user_id`` is threaded to the secret lookup so a ``scope='per_user'``
    source is introspected under the caller's own credential (used by the
    per-user ``…/my-secret/test`` endpoint). Materialize/admin callers leave it
    ``None`` and stay on the shared vault path.
    """
    probe = _Probe()
    try:
        async with _open_session(
            source,
            caller_user_id=caller_user_id,
            caller_agent_id=caller_agent_id,
            pinned=pinned,
            inner=inner,
            probe=probe,
        ) as session:
            _capture_instructions(source, session, pinned)
            probe.phase = "call"
            result = await session.list_tools()
            probe.phase = "response"
            out: List[ToolInfo] = []
            allowed = _pinned_allowlist() if pinned is not None else None
            for t in result.tools:
                if allowed is not None and t.name not in allowed:
                    continue
                schema = t.input_schema
                annotations = t.annotations
                read_only = annotations.read_only_hint if annotations else None
                out.append(
                    ToolInfo(
                        name=t.name,
                        description=t.description,
                        input_schema=schema,
                        read_only=read_only,
                    )
                )
    except BaseException as exc:
        await _observe_failure(
            source, probe, exc, caller_user_id=caller_user_id, caller_agent_id=caller_agent_id, pinned=pinned
        )
        if pinned is not None:
            _detach_upstream_failure(exc)
        raise
    _observe_success(source, probe, pinned)
    return out


def list_tools(
    source: Dict[str, Any],
    *,
    caller_user_id: Optional[str] = None,
    caller_agent_id: Optional[str] = None,
) -> List[ToolInfo]:
    """Sync wrapper around list_tools_async."""
    return asyncio.run(list_tools_async(source, caller_user_id=caller_user_id, caller_agent_id=caller_agent_id))


async def call_tool_async(
    source: Dict[str, Any],
    tool_name: str,
    arguments: Optional[Dict[str, Any]] = None,
    *,
    caller_user_id: Optional[str] = None,
    caller_agent_id: Optional[str] = None,
    pinned: Optional[PinnedConnection] = None,
    inner: Optional[httpx2.AsyncBaseTransport] = None,
    before_call: Optional[Callable[[], Awaitable[None]]] = None,
    reader_credential_only: bool = False,
    max_text_bytes: Optional[int] = None,
    sessions: Optional[RunSessions] = None,
) -> ToolCallResult:
    """Forward a single ``tool_name`` call to the upstream MCP described
    by ``source``.

    ``caller_user_id`` is threaded to the secret lookup so per-user
    scoped sources see the right credential. Materialize jobs (which
    have no calling user) leave it at ``None`` and stay on the shared
    vault / env-var path.
    """
    probe = _Probe()
    if reader_credential_only:
        caller_agent_id = None
    timings = mcp_call_timings.current()
    opening = time.monotonic()
    try:
        async with _open_session(
            source,
            caller_user_id=caller_user_id,
            caller_agent_id=caller_agent_id,
            pinned=pinned,
            inner=inner,
            probe=probe,
            reader_credential_only=reader_credential_only,
            sessions=sessions if pinned is None else None,
        ) as session:
            mcp_call_timings.since("session_ms", opening)
            _capture_instructions(source, session, pinned)
            if before_call is not None:
                try:
                    await before_call()
                except Exception as exc:
                    raise _CallerAbort(exc) from None
            probe.phase = "call"
            probe.session = session
            expect_reply = getattr(session, "expect_reply", None)
            if callable(expect_reply):
                expect_reply()
            if timings is not None:
                timings.call_sent()
            try:
                result = await session.call_tool(tool_name, arguments or {})
            except MCPError as exc:
                if pinned is None:
                    raise
                raise _pinned_rpc_failure(exc.code, exc.message) from None
            finally:
                if timings is not None:
                    timings.reply_received()
            probe.phase = "response"
            with mcp_call_timings.step("normalize_ms"):
                if max_text_bytes is None:
                    outcome = _normalize_result(result, probe.secrets, None)
                else:
                    outcome = await asyncio.to_thread(
                        mcp_call_timings.offloaded(_normalize_result), result, list(probe.secrets), max_text_bytes
                    )
    except BaseException as exc:
        leaf = _single_leaf(exc)
        if isinstance(leaf, _CallerAbort):
            raise leaf.original from None
        await _observe_failure(
            source, probe, exc, caller_user_id=caller_user_id, caller_agent_id=caller_agent_id, pinned=pinned
        )
        if pinned is not None:
            _detach_upstream_failure(exc)
            if leaf is not None and leaf is not exc:
                _detach_upstream_failure(leaf)
        raise
    _observe_success(source, probe, pinned)
    return outcome


def call_tool(
    source: Dict[str, Any],
    tool_name: str,
    arguments: Optional[Dict[str, Any]] = None,
    *,
    caller_user_id: Optional[str] = None,
    caller_agent_id: Optional[str] = None,
) -> ToolCallResult:
    """Sync wrapper around call_tool_async."""
    return asyncio.run(
        call_tool_async(
            source,
            tool_name,
            arguments,
            caller_user_id=caller_user_id,
            caller_agent_id=caller_agent_id,
        )
    )
