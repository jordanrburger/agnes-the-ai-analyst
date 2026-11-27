"""ChatManager: session state machine, lifecycle, WS attachment."""

from __future__ import annotations

import asyncio
import contextlib
import copy
import functools
import hashlib
import inspect
import json
import logging
import math
import os
import re
import threading
import time
from collections import OrderedDict, deque
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, NamedTuple
from uuid import uuid4

# `runner` is imported for the stdin-protocol constants it defines (the
# UNATTENDED approval decision) — it is stdlib-only at import time and does
# not import back into this module.
from app.auth import critical_actions
from app.chat import (
    agent_job_turns,
    agent_profile,
    agent_run_cancel,
    approval_actions,
    approval_level,
    approval_plain,
    approval_policy,
    approval_preview,
    artifact_state_notes,
    brain_page_note,
    crash_recovery,
    data_app_edit_notes,
    early_admission,
    inbound,
    memory_state_notes,
    routing,
    runner,
    runtime_handoff,
    share_request,
    slack_post_approval,
    turn_record,
)
from app.chat.action_mode import (
    ACTION_MODE_CLAUDE_MD,
    ACTION_MODE_ENV,
    ActionModeRefused,
    action_binding,
    is_action_mode_session,
    require_enforcing_provider,
    validate_action_session,
)
from app.chat.agent_run_chat import (
    ChatRun,
    chat_run_outcome,
    close_chat_run,
    open_chat_run,
    record_turn_end_frame,
)
from app.chat.answer_card import attach_card
from app.chat.approval_timeout import apply_held_action, plain_refused_result, stamp_action
from app.chat.approval_timeout import reply_mode as approval_timeout_reply
from app.chat.artifact_chat import is_artifact_bound, is_artifact_profile
from app.chat.artifact_chat import validate_bound_session as validate_companion_session
from app.chat.artifact_companion import (
    ARTIFACT_COMPANION_SLUG,
    CompanionRefused,
    CompanionResolution,
)
from app.chat.artifact_selection import grounded_target_of
from app.chat.artifact_sources import (
    ArtifactResolver,
    attach_artifact_sources,
    conversation_artifacts,
    declares_artifacts,
    derivation_guard,
    drop_artifact_claims,
    has_artifact_uses,
    strip_prior_parts,
)
from app.chat.audit import hash_args, write_audit
from app.chat.cant_help import attach_cant_help
from app.chat.card_answers import BUSY as ANSWER_BUSY
from app.chat.card_answers import CONFLICT as ANSWER_CONFLICT
from app.chat.card_answers import TAKEN as ANSWER_TAKEN
from app.chat.card_answers import Answered, CardAnswers, mark_sending
from app.chat.card_facts import ChatCardFacts
from app.chat.card_inbox import ENDED as CARD_ENDED
from app.chat.card_inbox import ChatCardInbox
from app.chat.channel_seat import ChannelBufferSink, ChannelSeatRefused
from app.chat.client_surface import UNKNOWN_SURFACE, client_surface
from app.chat.config import (
    ChatConfig,
    concurrency_cap_for,
    daily_spend_cap_for,
    sandbox_rails_url,
)
from app.chat.context_clear import is_clear_command
from app.chat.document_links import apply_document_claim_urls, resolve_document_claim_urls
from app.chat.durable_turns import ChatOwnedElsewhere, ChatTurnQuiescing, DurableTurns, TurnAlreadySettled
from app.chat.frame_seq import stamp_frame
from app.chat.message_parts import (
    build_message_parts,
    extend_tool_history,
    parts_to_tool_calls,
    parts_to_tool_results,
)
from app.chat.persistence import ChatRepository
from app.chat.profile_context import PROFILE_KV_PREFIX
from app.chat.profiles import ARTIFACT_DISCUSS_SLUG, DATA_APP_ASK_SLUG, WORKFLOW_DESIGNER_SLUG, ChatProfile
from app.chat.provider import (
    RUNNER_UNREACHABLE_RC,
    SandboxCapacityError,
    SandboxHandle,
    SandboxProvider,
)
from app.chat.push_notify import ChatPushNotifier
from app.chat.record_sources import attach_record_sources, declares_records
from app.chat.replay import append_frame
from app.chat.session_identity import content_principal
from app.chat.session_status import (
    build_status,
    counts_toward_cap,
    derive_state,
    publish_executing_turn,
    publish_session_status,
    read_executing_turn,
    session_cap_state,
    session_counts_toward_cap,
)
from app.chat.sources import RECORD_KINDS
from app.chat.sources import verdict as sources_verdict
from app.chat.turn_context import TurnRecord, publish_turn, read_turn, turn_labels
from app.chat.turn_usage import drain_turn_timing, drain_turn_usage
from app.chat.types import (
    COPILOT_ROUTING_PROTOCOL_VERSION,
    RELAY_PROTOCOL_VERSION,
    ChatSession,
    DuplicateClientMessage,
    SessionState,
    Surface,
)
from app.chat.workdir import WorkdirManager
from app.chat.workflow_designer import check_session as check_designer_session
from app.chat.workflow_designer import is_designer_session
from app.chat.workflow_designer import resolve_session as resolve_designer_session
from app.chat.workspace_preparation import WorkspacePreparation
from app.coordination.base import CoordinationUnavailable
from app.coordination.factory import coordination
from app.coordination.leases import default_holder_id
from app.observability import metrics as _metrics
from app.services.journey import mark_journey_by_email
from src.agent_runs import COMPLETION_UNVERIFIED, COMPLETIONS, completion_verified, summarize_answer
from src.agent_runnable import resolve_runnable_agent
from src.artifacts import action_dispatch
from src.audit_helpers import log_safe
from src.knowledge_repository import sandbox_route as knowledge_repository_sandbox
from src.llm_pricing import aggregate_cost_usd, call_cost_usd
from src.observability import otel as _otel
from src.product_events import emit as product_events
from src.product_events.schema import client_kind_for_surface
from src.repositories import (
    RequiresPostgresBackend,
    agents_repo,
    chat_cap_refusals_repo,
    chat_turns_repo,
    llm_usage_repo,
    ticket_repo,
    usage_repo,
    usage_turns_repo,
    use_pg,
    users_repo,
)
from src.repositories.agent_job_protocol_pg import TURN_ERROR, TURN_FINAL, TURN_INTERRUPTED
from src.repositories.agent_runs_pg import BIND_CANCELLED, RunDispatchRefused
from src.repositories.chat_turns_pg import FINALIZE_ALREADY, FINALIZE_APPLIED, FINALIZE_FAILED, FINALIZE_FENCED
from src.sharepoint_access.turn_marks import TurnMarksUnavailable
from src.source_access import session_audience
from src.source_access.refusals import SourceAccessRefusal
from src.source_access.outside_text import ENV_FLAG as OUTSIDE_TEXT_ENV
from src.source_access.outside_text import session_id_is_outside_text, session_is_outside_text
from src.source_access.session_origin import inherited_origin
from src.standing_instructions import capture as standing_capture

if TYPE_CHECKING:  # import cost only where it is free
    from app.chat.artifact_harvest import HarvestSummary
    from app.chat.computer_provider import ComputerSandboxProvider

logger = logging.getLogger(__name__)

_RULES_WITHHELD = object()

# Process-wide handle to the live ChatManager (Task 9). ``app/main.py``'s
# lifespan calls `set_current_chat_manager(app.state.chat_manager)` once
# CHAT-INIT settles (whatever it settled to — a real manager, or None when
# chat is disabled/degraded) — the SAME value it stores on
# ``app.state.chat_manager``. Request handlers already read the manager off
# ``request.app.state`` (see ``app/api/chat.py::_get_manager``); this
# singleton exists ONLY for callers with no ``Request`` to hand them one —
# namely the ``agent_response`` job-worker handler (``app/worker/kinds.py``),
# which runs a plain ``Callable[[dict], None]`` with no app object in scope.
#
# ``_current_loop`` is captured alongside it (the running loop at the
# moment ``set_current_chat_manager`` is called from ``app/main.py``'s
# async lifespan — i.e. the SAME loop uvicorn serves requests on, and the
# one every ``ChatManager`` lock/task/sink was created against). The job
# worker runs handlers synchronously in a thread (``asyncio.to_thread`` —
# see ``app/worker/runtime.py``), so calling back into ``ChatManager``'s
# async methods from there needs ``asyncio.run_coroutine_threadsafe(coro,
# get_current_chat_loop())``, never a fresh ``asyncio.run()`` in that
# thread — a new loop would break the manager's existing locks/tasks/sinks,
# which are asyncio primitives bound to the loop that created them.
_current_manager: ChatManager | None = None
_current_loop: asyncio.AbstractEventLoop | None = None


def set_current_chat_manager(manager: ChatManager | None) -> None:
    global _current_manager, _current_loop
    _current_manager = manager
    try:
        _current_loop = asyncio.get_running_loop()
    except RuntimeError:
        # Called from outside a running loop (e.g. a test that never awaits
        # anything first) — leave the loop unset rather than raise; a
        # worker-thread caller that needs it will simply see None and fail
        # closed (RuntimeError from the job handler, not a crash here).
        _current_loop = None


def get_current_chat_manager() -> ChatManager | None:
    return _current_manager


def get_current_chat_loop() -> asyncio.AbstractEventLoop | None:
    return _current_loop


def reclaim_paused_sandbox_from_thread(timeout: float = 60.0) -> bool:
    manager, loop = _current_manager, _current_loop
    if manager is None or loop is None or not loop.is_running():
        return False
    try:
        if asyncio.get_running_loop() is loop:
            return False
    except RuntimeError:
        pass
    deadline = time.monotonic() + timeout
    future = asyncio.run_coroutine_threadsafe(manager.reclaim_paused_sandbox_before(deadline), loop)
    try:
        return bool(future.result(timeout * 2))
    except Exception:
        logger.warning("host memory reclaim: freeing a paused chat sandbox failed", exc_info=True)
        return False


# Pricing lives in src/llm_pricing.py — model-aware and cache-aware. It
# replaced two constants hardcoded to Sonnet 4.6's $3/$15, which mispriced
# every other model this instance can be pinned to (a `claude-sonnet-5`
# instance over-estimated spend by 50%, an Opus one under-estimated it by
# ~3x) and had no rate at all for cached tokens.

# Coordination-backend TTLs for the shared rate-limit/quota counters
# (wave-2C task 4 — see _msg_window_key / _daily_token_keys). Both simply
# need to outlive the wall-clock bucket their key encodes; the counter
# resets to a fresh window the moment the bucket string itself rolls over
# (a new hour/day), not when the TTL expires — the TTL only protects
# against the old bucket's key lingering in the backend forever.
_MSG_WINDOW_TTL_SEC = 2 * 3600  # hour bucket + 1h headroom
_DAILY_SPEND_TTL_SEC = 25 * 3600

_DAILY_SPEND_SEED_LEASE_TTL_SEC = 15

# Leader-lease name + TTL for the paused-sandbox TTL sweep inside
# _reap_once (wave-2C task 3). ~90s: comfortably longer than a single
# sweep normally takes (so a healthy replica's own `lease_release` in the
# `finally` clears it long before expiry) but short enough that a replica
# that crashes mid-sweep self-heals within one extra reaper tick or two
# (the reaper runs every 60s — see `_idle_reaper_loop`), not minutes.
_PAUSED_SWEEP_LEASE_NAME = "paused-sandbox-sweep"
_PAUSED_SWEEP_LEASE_TTL_SEC = 90

# Grace window before the orphan sweep (`reap_orphan_sandboxes`) will consider
# a provider-side sandbox unowned. `_spawn_runner` returns before
# `set_sandbox_ref` persists the reference, so a just-created sandbox has no
# row for a short moment — 120s is far beyond that window while still reaping
# a crashed gateway's leftovers on the following tick.
_ORPHAN_SWEEP_MIN_AGE_SEC = 120
_UNOWNED_SESSION_SIGHTINGS = 2
_COMPUTER_SANDBOX_PREFIX = "computer:"
_UNOWNED_SESSION_SWEEP_EVERY_TICKS = 10
COMPUTER_SANDBOX_PREFIX = "computer:"


_CRASH_PUMP_DRAIN_SEC = 5.0

_DOCUMENT_LINK_BUDGET_SEC = 2.0


def _drop_unresolved_claims(sources: dict[str, Any]) -> None:
    claims = sources.get("claims")
    if isinstance(claims, list):
        sources["claims"] = [
            c
            for c in claims
            if not (isinstance(c, dict) and (c.get("kind") == "artifact" or c.get("kind") in RECORD_KINDS))
        ]


def _owner_by_email(user_email: str) -> dict | None:
    return users_repo().get_by_email(user_email)


async def _resolve_document_links_off_loop(sources: dict[str, Any], user_email: str) -> dict | None:
    deadline = time.monotonic() + _DOCUMENT_LINK_BUDGET_SEC
    owner = await asyncio.to_thread(_owner_by_email, user_email)
    if not owner:
        return None
    try:
        urls = await asyncio.wait_for(
            asyncio.to_thread(resolve_document_claim_urls, sources, owner, None, deadline),
            timeout=max(deadline - time.monotonic(), 0.0),
        )
    except TimeoutError:
        logger.warning(
            "document link resolution exceeded %.1fs; sending the frame without links", _DOCUMENT_LINK_BUDGET_SEC
        )
        return owner
    apply_document_claim_urls(sources, urls)
    return owner


# How many times a spawn may free a slot and try again before giving up
# (`_spawn_with_capacity_reclaim`). Each attempt reclaims exactly one
# sandbox, so this bounds how much of a full host one attach may evict —
# a handful covers the racing-spawns case without letting one user's
# attach sweep every parked conversation off the box.
_SPAWN_RECLAIM_MAX_ATTEMPTS = 3
_COMPUTER_RUNNER_RETRY_DELAYS = (2.0, 5.0, 10.0)

#: How long a started pre-warm suppresses the next one for the same chat.
#: Shorter than the engine's own idle grace (60 s, after which it parks the
#: sandbox), so a user who wanders off and comes back re-warms rather than
#: finding the bet already spent — and long enough that clicking in and out of
#: the composer costs one pre-warm, not one per click.
_PREWARM_COOLDOWN_SECONDS = 30.0
_PREWARM_STARTUP_SECONDS = 60.0
_PREWARM_IDLE_SECONDS = 60.0

_ARTIFACT_STATE_RECHECK_S = 0.25

# Session routing lease (wave-2F task 1 — see app/chat/routing.py). Claimed
# for `chat:{chat_id}` when a session becomes live in this process's
# `self._live` (_spawn_live / _resume_from_row), renewed once per
# idle-reaper tick (_reap_once, ~60s cadence — see _idle_reaper_loop),
# released on teardown (kill()). 180s = 3x the reaper cadence, same
# heartbeat-safety-margin convention as run_with_lease's ttl_s/3 renew
# interval (app/coordination/leases.py) — a single missed reaper tick must
# not lose the lease.
_ROUTING_LEASE_TTL_SEC = 180
_COPILOT_TICKET_REFRESH_SECONDS = 50 * 60
TURN_FAILED_REASON = "turn_failed"
DELIVERY_FAILED_AFTER_PERSIST_MESSAGE = "Your message was saved, but the agent did not receive it. Send it again."
_ROUTING_READY_TIMEOUT_SEC = 30.0
_CRASH_LOG_KINDS = frozenset(
    {
        "runner_exception",
        "context_exhausted",
        "human_input_timeout",
        "turn_idle_timeout",
        "model_unavailable",
        "subprocess_crashed",
        "server_restarting",
        "delivery_failed",
        "copilot_error",
        "budget_exhausted",
        "run_budget_exhausted",
        "task_yielded",
        "engine_error",
        "engine_session_unusable",
        "engine_question_failed",
        "engine_approval_failed",
        "rate_limited",
        "turn_paused",
    }
)
_RUNNER_EXCEPTION_TYPES = frozenset(
    {
        "CLIJSONDecodeError",
        "CLIConnectionError",
        "CLINotFoundError",
        "ProcessError",
        "MessageParseError",
        "ResultError",
        "ClaudeSDKError",
        "ExceptionGroup",
        "RuntimeError",
        "TimeoutError",
        "ConnectionError",
        "OSError",
        "ValueError",
        "TypeError",
        "KeyError",
        "AttributeError",
    }
)
_UNPERSISTED_TURN_ERRORS = frozenset(
    {
        "human_input_timeout",
        "delivery_failed",
        "agent_access",
        "companion_access",
        "job_session_busy",
        "session_plugins_changed",
        "session_plugins_unverifiable",
        "session_awaiting_import",
    }
)


_ASSISTANT_MESSAGE_FIELDS = (
    "content",
    "tool_calls",
    "parts",
    "tokens_in",
    "tokens_out",
    "cache_read_tokens",
    "cache_creation_tokens",
    "llm_calls",
    "llm_duration_ms",
    "llm_ttfb_ms",
    "model",
    "spend_usd",
)
_ANSWER_FRAME_FIELDS = (
    "tool_calls",
    "parts",
    "tokens_in",
    "tokens_out",
    "cache_read_tokens",
    "cache_creation_tokens",
    "llm_calls",
    "llm_duration_ms",
    "llm_ttfb_ms",
    "model",
    "spend_usd",
)

# Upper bound on ChatManager._session_locks (see that field's docstring in
# __init__ for the full reasoning): a per-chat_id asyncio.Lock registry
# that used to grow forever. Generous headroom over any realistic number
# of concurrently-relevant sessions on one gateway process — this only
# starts trimming once tens of thousands of distinct chat_ids have ever
# been attached here.
_SESSION_LOCKS_MAX_ENTRIES = 10_000

# Same bounding rationale as _SESSION_LOCKS_MAX_ENTRIES, for
# ChatManager._cap_locks (one entry per distinct user_email this process has
# ever resumed a session for, not per chat_id — grows far slower in practice).
_CAP_LOCKS_MAX_ENTRIES = 10_000

# Upper bound on ChatManager._accepted_msg_ids — the per-process record of
# ``client_msg_id``s already accepted, which makes one submit idempotent at
# the manager's single user-message ingress (#1973). Sized for "recent
# enough that a re-delivery of the same submit is still plausible", not for
# a session's whole history: a duplicate arrives within one turn (a retry, a
# reconnect, a double submit), never thousands of messages later.
_ACCEPTED_MSG_IDS_MAX_ENTRIES = 2_048

# How long a ``client_msg_id`` claim is remembered in the coordination
# backend (see ``claim_user_message``). A duplicate submit arrives within one
# turn — a retry, a reconnect, a double submit — so this only has to outlive
# the longest turn, not the conversation. Long enough that the window can
# never be the reason a duplicate slips through; short enough that a
# coordination backend does not accumulate claims for sessions long gone.
_MSG_CLAIM_TTL_SEC = 3600

# The one holder id every message claim is written under. This lease is used
# as an atomic set-if-absent, not as a lease anybody renews or owns: the
# question it answers is "has this submit already been accepted", so who
# claimed it is not information any reader needs.
_MSG_CLAIM_HOLDER = "accepted"


def _msg_claim_key(chat_id: str, client_msg_id: str) -> str:
    return f"chat-msg-claim:{chat_id}:{client_msg_id}"


class _ClaimAcquireState:
    """Shared state between ``claim_user_message``'s coroutine and the
    worker thread that runs its ``lease_acquire`` call — the handshake that
    makes releasing a claim, when the coroutine is cancelled mid-acquire,
    airtight instead of a race.

    ``lock`` makes "the worker thread finished and published a result"
    (``finished`` set) and "the coroutine gave up" (``abandoned`` set)
    mutually exclusive — exactly one of the two ever observes, under the
    lock, that the other already happened, and it is that side that
    releases a real claim:

    - Thread wins BEFORE the coroutine marks itself abandoned: the thread
      publishes ``claimed``/``finished`` and returns normally; the coroutine
      later sees ``finished and claimed`` in its ``CancelledError`` handler
      and releases the claim itself (``claim_user_message``).
    - The coroutine marks itself abandoned BEFORE the thread finishes: the
      thread's own ``with state.lock`` check then sees ``abandoned`` and
      releases the claim itself, in-thread, right after its ``lease_acquire``
      call returns (``_acquire_claim_in_thread``) — this can happen well
      after the cancelled coroutine has already raised back to its own
      caller, which is fine: nothing downstream needs the release to be
      synchronous with the cancellation, only for the claim to end up
      released before a Resend re-reads its state.

    There is no task to re-inspect and nothing ever loops — see
    ``_acquire_claim_in_thread`` and ``claim_user_message`` for the two ends
    of the handshake.
    """

    __slots__ = ("abandoned", "claimed", "finished", "lock")

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.finished = False  # the worker thread's lease_acquire call returned
        self.claimed = False  # ...and it actually won the lease (meaningful only once finished)
        self.abandoned = False  # the coroutine gave up (was cancelled) before `finished` was set


def _acquire_claim_in_thread(state: _ClaimAcquireState, key: str, chat_id: str, client_msg_id: str | None) -> bool:
    """Runs entirely on a worker thread via ``asyncio.to_thread`` — the only
    place ``lease_acquire`` (and, when needed, ``lease_release``) is called
    for one claim attempt, so the awaiting coroutine's cancellation can
    never race a second call to either.

    Fails OPEN on a ``coordination()``/``lease_acquire`` failure: the
    ``except Exception`` below logs and treats it as ``claimed = False,
    accept = True`` — the caller may proceed, but there is nothing real to
    release either way, so ``state.claimed`` stays ``False`` and the
    ``if state.abandoned`` branch below never releases anything for it.

    Returns the ACCEPT decision (``True`` = the caller may proceed) when the
    coroutine is still there to receive it. If, by the time ``lease_acquire``
    returns, ``state.abandoned`` is already set — the coroutine gave up
    first, under ``claim_user_message``'s ``CancelledError`` handler — this
    function releases a real claim itself, right here in this same thread,
    instead of returning it to a coroutine that will never read the return
    value (its own awaiting future was already cancelled). That release can
    finish well after the cancelled coroutine has already raised back to its
    caller: the two are decoupled by design, since nothing downstream needs
    them to be synchronous — only for the claim to end up released, with no
    further await or retry loop on either side.
    """
    try:
        claimed = coordination().lease_acquire(key, _MSG_CLAIM_HOLDER, ttl_s=_MSG_CLAIM_TTL_SEC)
        accept = claimed
    except Exception:
        logger.warning(
            "message-claim backend unavailable for %s (client_msg_id=%s) — accepting the send",
            chat_id,
            client_msg_id,
            exc_info=True,
        )
        claimed = False
        accept = True
    with state.lock:
        if state.abandoned:
            release_now = claimed
        else:
            state.claimed = claimed
            state.finished = True
            release_now = False
    if release_now:
        # The coroutine that would normally own this release already gave up
        # (it was cancelled before this call returned) — finish the
        # handshake right here, in this same worker thread, rather than
        # leaving a lease this call only just won orphaned for the claim's
        # whole TTL. This can only run AFTER the real lease_acquire above,
        # never before it, so it cannot race a release against a claim this
        # call has not actually taken yet.
        try:
            coordination().lease_release(key, _MSG_CLAIM_HOLDER)
        except Exception:
            logger.warning("could not release message claim for %s (client_msg_id=%s)", chat_id, client_msg_id)
    return accept


def _current_tool_fingerprint() -> str | None:
    try:
        from app.api.mcp.foundation_tools import feature_tool_fingerprint

        return feature_tool_fingerprint()
    except Exception:
        logger.warning("tool-set fingerprint unavailable", exc_info=True)
        return None


def _agent_uses_git_broker(agent_id: object) -> bool:
    """Whether a native sandbox for ``agent_id`` gets the git broker leg (§D).

    ``src.agent_credentials.agent_has_git_credential`` — tolerant by
    construction (a DuckDB-backed or failed vault read is "no") — imported
    lazily so this module stays importable without the vault.
    """
    from src.agent_credentials import agent_has_git_credential

    return agent_has_git_credential(agent_id)


_ENGINE_RETIRE_MAX_FAILURES = 3
_ENGINE_TOOL_FINGERPRINTS_MAX = 10_000


#: Sentinel for ``LiveSession.native_exec_fingerprint`` before the first
#: turn boundary has established a baseline — distinct from every real
#: fingerprint (``None`` included, which means "no profile / no override").
_NATIVE_FP_UNSET = "\x00native-exec-fingerprint-unset\x00"


async def _native_agent_exec_fingerprint(agent_id: str) -> str | None:
    """Canonical fingerprint of the runner-env overrides the agent's CURRENT
    execution profile would hand a freshly spawned native runner for
    ``agent_id`` — ``None`` for no profile / no override.

    Mirrors ``kai_engine_provider.py``'s ``_profile_fingerprint`` freshness
    check for the native runner (Devin review on #2787, "native session
    limits remain stale"): a native runner reads ``AGNES_MAX_TURNS`` /
    ``AGNES_PER_TOOL_CALL_SECONDS`` — and passes ``max_turns`` into
    ``ClaudeAgentOptions`` — exactly once, at spawn, and never again, so this
    is compared at every turn boundary rather than trusted to stay current
    for the sandbox's whole life.

    Raises whatever ``load_effective_profile(strict=True)`` raises on a
    genuine repository read failure — never on the frozen-DuckDB-backend "no
    such table" case, which that loader already turns into a clean ``None``
    regardless of ``strict`` — so the caller can tell "confirmed unchanged"
    apart from "couldn't tell".
    """
    from app import agent_execution_policy as _exec_policy

    profile = await asyncio.to_thread(_exec_policy.load_effective_profile, agent_id, strict=True)
    overrides = _exec_policy.runner_env_overrides(profile)
    return json.dumps(overrides, sort_keys=True) if overrides else None


async def claim_user_message(chat_id: str, client_msg_id: str | None) -> bool:
    """Claim the right to PERSIST one submit. ``True`` = go ahead (#1973).

    ``lease_acquire`` is an atomic set-if-absent on both backends (redis
    ``SET NX PX``; the in-memory backend's own exclusive acquire), so exactly
    one caller can ever win a given ``(chat_id, client_msg_id)`` — which is
    what makes this correct where a check-then-act on a process-local set is
    not: two coroutines racing the same submit (a client re-sending on a
    reconnect while the original frame is still being processed), and two
    replicas of a role-split deployment both reaching a persist path for it.

    Callers MUST make the claim immediately before the persist and nowhere
    earlier: a claim burned by a path that then raises (``SessionNotFound``
    while a sandbox is still booting) would defeat the retry that exists for
    exactly that case. Release it with ``release_user_message_claim`` if the
    persist itself fails.

    Fails OPEN — an unreachable coordination backend returns ``True``. A
    duplicate question is a visible annoyance; a silently dropped question is
    a lost one, and this guard is not the only thing standing between the
    reported bug and the user (see ``ChatManager._accepted_msg_ids``).

    Cancellation-safe: ``lease_acquire`` runs on a worker thread
    (``asyncio.to_thread``) that cannot be stopped once started, so a caller
    cancelled while awaiting it (server shutdown draining the WS handler, or
    any caller cancelling a send) could otherwise leave a claim the thread
    still wins ORPHANED for its whole TTL — a retry under the same
    ``client_msg_id`` would then see it as busy forever. This is closed by a
    small handshake (``_ClaimAcquireState``, ``_acquire_claim_in_thread``)
    rather than by re-awaiting anything: the actual ``lease_acquire`` call
    (and, when needed, ``lease_release``) is entirely owned by the worker
    thread, which — under a plain ``threading.Lock`` shared with this
    coroutine — decides, atomically with this coroutine's own cancellation
    handling, which one of them releases a claim that was actually won:

    - If the thread finishes (and wins) BEFORE this ``except
      asyncio.CancelledError`` block runs, it publishes ``finished``/
      ``claimed`` and returns; this coroutine sees ``finished and claimed``
      below and releases the claim itself with one, single, best-effort
      ``await release_user_message_claim(...)``.
    - If this coroutine marks itself ``abandoned`` FIRST (the thread is
      still blocked on, or hasn't yet returned from, ``lease_acquire``), the
      thread's own check inside ``_acquire_claim_in_thread`` sees
      ``abandoned`` once it does finish and releases the claim there,
      synchronously, in that same worker thread — with no coroutine, task or
      await involved on this side at all.

    Either way exactly one release happens and the other side does nothing,
    regardless of ordering (cancelled before or after the real acquire
    completes) — and the SECOND case means the worker thread's release can
    complete strictly AFTER this coroutine has already raised
    ``CancelledError`` back to its own caller. That is fine: nothing here
    needs the release to be synchronous with this call's exit, only for the
    claim to end up released before a Resend under the same ``client_msg_id``
    reads its state. This needs no retry loop and no extra task — there is
    exactly one await point in the happy path and at most one more (that
    single best-effort release) in cleanup — so nothing here can ever spin
    the event loop instead of yielding to it.
    """
    if not client_msg_id:
        return True
    key = _msg_claim_key(chat_id, client_msg_id)
    state = _ClaimAcquireState()
    try:
        return await asyncio.to_thread(_acquire_claim_in_thread, state, key, chat_id, client_msg_id)
    except asyncio.CancelledError:
        with state.lock:
            state.abandoned = True
            won_already = state.finished and state.claimed
        if won_already:
            # The worker thread finished (and won) before we could mark
            # ourselves abandoned, so releasing it is on us. Single
            # best-effort attempt: release_user_message_claim already
            # swallows whatever the backend throws, and a further
            # cancellation landing on THIS await is an accepted residual gap
            # rather than something to retry-loop around.
            await release_user_message_claim(chat_id, client_msg_id)
        raise
    except Exception:
        # Defense in depth: `_acquire_claim_in_thread` already fails open on
        # its own (a `coordination()`/`lease_acquire` failure never escapes
        # it), so this only guards an unexpected bug elsewhere in the
        # handshake — never let one turn into a dropped message.
        logger.warning(
            "message-claim backend unavailable for %s (client_msg_id=%s) — accepting the send",
            chat_id,
            client_msg_id,
            exc_info=True,
        )
        return True


async def is_user_message_claimed(chat_id: str, client_msg_id: str | None) -> bool:
    """Whether some producer currently holds the claim on this submit id — a
    READ (``lease_owner``), never an acquire, so asking does not take the
    claim from the send that will follow. An unreachable backend answers
    ``False``: the caller then re-attempts the send, whose own claim (which
    fails open the same way) decides."""
    if not client_msg_id:
        return False
    try:
        owner = await asyncio.to_thread(coordination().lease_owner, _msg_claim_key(chat_id, client_msg_id))
    except Exception:
        logger.warning("could not read the claim on %s/%s; treating it as released", chat_id, client_msg_id)
        return False
    return owner is not None


def _fenced_by_agent(agent_id: str | None) -> contextlib.AbstractContextManager[None]:
    if not agent_id:
        return contextlib.nullcontext()
    from app.chat.agent_use import using_agent

    return using_agent(str(agent_id))


async def release_user_message_claim(chat_id: str, client_msg_id: str | None) -> None:
    """Give a won claim back, for a persist that then failed.

    Without this, an ``append_message`` that raises would leave the submit
    claimed for the whole TTL and the client's retry would be dropped as a
    duplicate of a message that was never stored.
    """
    if not client_msg_id:
        return
    try:
        await asyncio.to_thread(coordination().lease_release, _msg_claim_key(chat_id, client_msg_id), _MSG_CLAIM_HOLDER)
    except Exception:
        logger.warning("could not release message claim for %s (client_msg_id=%s)", chat_id, client_msg_id)


# Poll-fallback cadence for ChatManager._inbound_consumer_loop (wave-2F
# task 4). The coordination-backend pub/sub notify (app.chat.inbound.
# subscribe_notify) wakes the loop promptly in the common case; this is
# only the backstop for a missed/undelivered notify (subscribe raced a
# publish, or a redis blip ate the publish) — short enough that an
# inbound message published while the owner's consumer is mid-poll still
# lands well within one interactive turn's patience, long enough not to
# spin the coordination backend with a tight per-session poll loop across
# many concurrently live sessions.
_INBOUND_POLL_INTERVAL_SEC = 2.0


def runner_model(agent_id: str | None) -> str:
    from app.instance_config import get_value
    from src.repositories import agents_repo

    agent = agents_repo().get_by_id(agent_id, include_managed=True) if agent_id else None
    if agent and agent.get("deleted_at") is None:
        pinned = agent.get("model")
        if isinstance(pinned, str) and pinned.strip():
            return pinned.strip()
    llm = get_value("chat", "llm", default={})
    model = llm.get("model") if isinstance(llm, dict) else None
    return model.strip() if isinstance(model, str) else ""


def vertex_background_env(llm_provider: str) -> dict[str, str]:
    from app.instance_config import get_value

    if llm_provider != "vertex":
        return {}
    from connectors.llm.factory import resolve_model_tier

    value = get_value("chat", "vertex_background_model", default="")
    model = value.strip() if isinstance(value, str) else ""
    if not model:
        model = resolve_model_tier("haiku")
    return {"ANTHROPIC_DEFAULT_HAIKU_MODEL": model} if model else {}


def copilot_runner_policy(
    agent_id: str | None, *, surface: str = "web", session_id: str | None = None, config: Any = None
) -> dict[str, Any]:
    from app.chat.copilot_policy import ANTHROPIC_WIRE, current_model_policy, current_routing_policy, purpose_for
    from src.repositories import agents_repo, chat_session_repo

    if session_id is not None and surface == Surface.API.value:
        from app.chat.copilot_background_runs import worker_policy

        if worker := worker_policy(session_id):
            return worker

    repo = agents_repo()
    agent = repo.get_by_id(agent_id, include_managed=True) if agent_id else None
    pinned = agent.get("model") if agent and agent.get("deleted_at") is None else None
    if agent and agent.get("deleted_at") is None and session_id is not None and surface == Surface.WEB.value:
        from app.chat.copilot_choice import effective_agent

        pinned = (effective_agent(agent, chat_session_repo().get_session(session_id), config) or {}).get("model")
    selected = current_model_policy(purpose=purpose_for(surface), pinned_model=pinned, config=config)
    policy: dict[str, Any] = selected.as_dict()
    automatic = current_routing_policy(config) if not pinned and selected.wire == ANTHROPIC_WIRE else None
    if automatic is not None:
        policy.update(automatic.tiers["light"].as_dict())
        policy["copilot_routing"] = {"max_changes": automatic.max_changes}
    if surface == Surface.WEB.value:
        scope = repo.get_scope(agent_id) if agent_id else []
        context = {"agent": agent, "scope": scope, "tools": _current_tool_fingerprint()}
        policy["copilot_context"] = hashlib.sha256(
            json.dumps(context, sort_keys=True, default=str).encode()
        ).hexdigest()
    return policy


def _requires_verified_retirement(session: Any) -> bool:
    reference = getattr(session, "sandbox_id", None)
    return bool(
        session is not None
        and (
            getattr(session, "relay_protocol_version", None) in (0, 4, 5)
            or (isinstance(reference, str) and reference.startswith("copilot-gateway:"))
        )
    )


def agnes_server_url(provider: str = "") -> str:
    """Server URL the chat sandbox and the seeded workspace use to reach Agnes.

    Thin alias for :func:`app.chat.config.sandbox_rails_url` — the resolution
    lives there because ``egress_compose_mismatches`` and the boot gate must
    judge the URL that actually ships, and config.py is the module both can
    import (this one imports it, not the other way round). The name stays here
    because it is the import path every caller, test and infra comment names.

    ``provider`` is the configured ``chat.provider``. It matters: the
    ``docker`` sandbox is a container on an internal, no-route-out bridge and
    needs a container-reachable address, while the ``kai-agent`` engine's
    sandbox is a remote microVM that needs the public origin. Pass it wherever
    it is known; the default (``""``) keeps the historical public-first order.

    Feeds both the sandbox env (``AGNES_SERVER``, read by the agnes CLI) and
    the workspace seed (``WorkdirManager.server_url`` in app/main.py) so the
    two rails can never drift apart again.
    """
    return sandbox_rails_url(provider)


def engine_session_id(config) -> str | None:
    """A caller-owned session id when the configured provider is the embedded
    kai-agent engine, else None (repo generates its usual ``chat_<hex>``).

    Engine-backed sessions share their id with the engine's own chat row,
    whose Postgres column is a uuid — ``chat_<hex>`` is rejected there
    outright (the same constraint ``POST /api/kai/sessions`` documents).
    Decided at CREATE time so every downstream surface (WS URL, repo row,
    engine ``body.id``) carries one key — and shared between
    ``ChatManager.create_session`` and its producer twin
    ``resolve_or_create_slack_session``, because a Slack DM row minted in the
    old shape on an engine instance would de-dupe to a permanently
    unspawnable session.
    """
    if getattr(config, "provider", "") != "kai-agent":
        return None
    import uuid

    return str(uuid.uuid4())


def _mint_engine_files_token(user_email: str, chat_id: str) -> str:
    """Engine session JWT for the turn-end harvest's file reads (#2268).

    Late import, mirroring ``kai_engine_provider._default_mint``:
    ``app.api.kai`` pulls FastAPI and the repo factories, none of which this
    module needs at import time (tests inject a fake mint). Synchronous — it
    signs and writes a credential row — so event-loop callers go through
    ``asyncio.to_thread``.
    """
    from app.api.kai import mint_engine_session_token

    token, _expires = mint_engine_session_token(user_email, chat_id)
    return token


class ConcurrencyCapHit(Exception):
    """Raised when a user already has the maximum allowed active sessions.

    Carries the two NUMBERS, and the ids they were counted from, alongside
    the sentence. The sentence was the only thing a caller could reach, so
    every surface that wanted to say "3 of 3" either parsed it back out or —
    what actually happened — said nothing and left the reader with a refusal
    they could not act on (#2593). ``str(exc)`` is unchanged: it is what the
    logs and the ``hint`` field have always carried.

    ``session_ids`` is what the cap counted, so a client can name the
    conversations holding the slots rather than telling the reader to go and
    find them. Empty on the producer-side path, which counts leases without
    enumerating them.
    """

    def __init__(
        self,
        message: str,
        *,
        active: int = 0,
        cap: int = 0,
        session_ids: tuple[str, ...] = (),
    ) -> None:
        super().__init__(message)
        self.active = active
        self.cap = cap
        self.session_ids = session_ids


class SessionNotFound(Exception):
    pass


class SessionRuntimeUnavailable(RuntimeError):
    code = "session_runtime_unavailable"
    persisted = False
    persisted_message_id: str | None = None
    client_msg_id: str | None = None


class SessionRuntimeInfrastructureFailure(SessionRuntimeUnavailable):
    pass


class SessionPluginsChanged(SessionRuntimeUnavailable):
    code = "session_plugins_changed"

    def __init__(self, chat_id: str) -> None:
        self.chat_id = chat_id
        super().__init__(
            "This conversation can't continue because its plugins could not be matched to your current plugin access. "
            "Its history and saved files remain readable; start a new conversation to keep working."
        )


_CONTINUE_OR_RETRY = ("continue_without_plugins", "retry")
_RETRY_ONLY = ("retry",)
_CONTINUE_OR_RETRY_COPY = "You can continue now without plugins, or try again once it's fixed."

_PLUGIN_CHECK_CAUSES: dict[str, tuple[str, str, str, tuple[str, ...]]] = {
    "conversation_user_unavailable": (
        "This conversation's plugins can't be checked because the account this conversation runs as is "
        "deactivated or no longer exists.",
        "admin",
        f"An admin can reactivate the account. {_CONTINUE_OR_RETRY_COPY}",
        _CONTINUE_OR_RETRY,
    ),
    "agent_unavailable": (
        "This conversation's plugins can't be checked because its agent no longer exists.",
        "admin",
        f"An admin can tell you what replaced the agent. {_CONTINUE_OR_RETRY_COPY}",
        _CONTINUE_OR_RETRY,
    ),
    "agent_owner_unavailable": (
        "This conversation's agent is paused because its owner's account is deactivated.",
        "admin",
        "An admin can reactivate the owner's account or move the agent to a new owner. Try again once that's done.",
        _RETRY_ONLY,
    ),
    "check_failed": (
        "This conversation's plugins can't be checked because the plugin check did not finish.",
        "admin",
        "Try again in a moment. If it keeps failing, an admin can check the server logs. " + _CONTINUE_OR_RETRY_COPY,
        _CONTINUE_OR_RETRY,
    ),
}


class SessionPluginsUnverifiable(SessionPluginsChanged):
    code = "session_plugins_unverifiable"

    def __init__(self, chat_id: str, cause: str) -> None:
        self.cause = cause if cause in _PLUGIN_CHECK_CAUSES else "check_failed"
        reason, fixed_by, fix, actions = _PLUGIN_CHECK_CAUSES[self.cause]
        self.chat_id = chat_id
        self.fixed_by = fixed_by
        self.actions = actions
        SessionRuntimeUnavailable.__init__(self, f"{reason} {fix}")

    def detail(self) -> dict[str, Any]:
        return {
            "cause": self.cause,
            "fixed_by": self.fixed_by,
            "actions": list(self.actions),
        }


def session_refusal_detail(exc: SessionRuntimeUnavailable) -> dict[str, Any]:
    detail = getattr(exc, "detail", None)
    return detail() if callable(detail) else {}


def channel_refusal_text(exc: SessionRuntimeUnavailable) -> str:
    if not isinstance(exc, SessionPluginsUnverifiable) or "continue_without_plugins" not in exc.actions:
        return str(exc)
    return (
        f"{exc} To continue without plugins, open this conversation in the web app and choose "
        f"Continue without plugins, or run `agnes chat sessions continue-without-plugins {exc.chat_id}`."
    )


class ComputerStartFailed(SessionRuntimeUnavailable):
    code = "computer_start_failed"

    def __init__(self, chat_id: str, reason: str, message: str) -> None:
        self.chat_id = chat_id
        self.reason = reason
        super().__init__(message)


def _forwarded_refusal_frame(exc: SessionRuntimeUnavailable, entry: dict) -> dict:
    from_channel = entry.get("slack") or entry.get("reply_origin")
    return {
        "type": "error",
        "kind": exc.code,
        "message": channel_refusal_text(exc) if from_channel else str(exc),
        **session_refusal_detail(exc),
        "turn_id": entry.get("turn_id"),
        "persisted": True,
        "persisted_message_id": entry.get("message_id"),
        "client_msg_id": entry.get("client_msg_id"),
    }


class SessionAwaitingImport(SessionRuntimeUnavailable):
    code = "session_awaiting_import"

    def __init__(self, chat_id: str) -> None:
        self.chat_id = chat_id
        super().__init__(
            "This conversation was started before chat on this instance was upgraded, and its files have not been "
            "moved over yet. Its history stays readable; start a new conversation to keep working."
        )


class SessionComputersDisabled(SessionRuntimeUnavailable):
    code = "computers_disabled"

    def __init__(self, chat_id: str) -> None:
        self.chat_id = chat_id
        super().__init__(
            "Computers are turned off on this instance, so this conversation, which ran in a computer, "
            "cannot continue. Start a new conversation."
        )


def _workspace_transfer_refusal(chat_id: str, exc: Exception) -> SessionRuntimeUnavailable:
    from app.chat.runtime_workspace import WorkspaceTransferError, prepared

    try:
        imported = prepared(chat_id)
    except (WorkspaceTransferError, OSError):
        imported = True
    if imported:
        return SessionRuntimeUnavailable(str(exc))
    logger.warning("runtime handoff: %s is not imported yet: %s", chat_id, exc)
    return SessionAwaitingImport(chat_id)


class AgentRunCancelled(SessionNotFound):
    def __init__(self, chat_id: str, run_id: str | None = None) -> None:
        super().__init__(f"session {chat_id} belongs to a cancelled agent run {run_id or ''}".rstrip())
        self.chat_id = chat_id
        self.run_id = run_id


class UserMessageClaimBusy(Exception):
    """``send_user_message`` found the submit's ``client_msg_id`` claimed by
    another producer whose row is NOT confirmed yet — a replica (or this
    process) mid-insert. Not a duplicate: the other insert can still fail
    and release the claim, so acknowledging ``duplicate: true`` here would
    make the client drop a submit that never landed (review on #2701,
    round 10). The caller waits and asks again: the row appears (a real
    duplicate), or the claim is released (the retry proceeds).
    """

    def __init__(self, chat_id: str, client_msg_id: str | None) -> None:
        super().__init__(f"user message {client_msg_id} for {chat_id} is claimed by a producer still in flight")
        self.chat_id = chat_id
        self.client_msg_id = client_msg_id


class UserMessagePersistedButUndelivered(Exception):
    """``send_user_message`` wrote the user row but could not hand it to the
    runner (a stdin write, the inbound publish, an audit write failed).

    Distinct from a failure BEFORE the persist on purpose (Devin Review on
    #2701): the client must not put the text back for a retry — a retry is
    a new ``client_msg_id`` and lands a second copy of the row — but must
    keep the bubble and say the agent never received it. ``message_id`` is
    the row that exists; ``client_msg_id`` names the submit for the client.
    """

    def __init__(self, message_id: str | None, client_msg_id: str | None) -> None:
        super().__init__(f"user message {message_id} persisted but not delivered")
        self.message_id = message_id
        self.client_msg_id = client_msg_id

    @property
    def reason(self) -> str | None:
        return "concurrency_cap" if isinstance(self.__cause__, ConcurrencyCapHit) else None


class ChatShuttingDown(Exception):
    """Raised once :meth:`ChatManager.shutdown` has begun draining.

    The drain pauses or kills the sessions that are live when it starts; a
    session created (or resumed) behind it would own tasks and a sandbox
    that nothing is left to tear down — the lifespan is already on its way
    to closing the databases. So every entry point that can make a session
    live refuses from that moment: an in-flight caller (typically the
    ``agent_response`` job handler, whose worker loop is cancelled AFTER
    the drain) gets a clean, typed refusal it can report and the successor
    process can retry, rather than silently leaking a live session past
    teardown.
    """


_EXPECTED_START_REFUSALS: tuple[type[BaseException], ...] = (
    ConcurrencyCapHit,
    SessionNotFound,
    SessionRuntimeUnavailable,
    ChatShuttingDown,
    CompanionRefused,
    ChatTurnQuiescing,
    ChatOwnedElsewhere,
    ActionModeRefused,
    agent_job_turns.TakeoverDeferred,
)


def _is_expected_start_refusal(exc: BaseException) -> bool:
    from src.workflows.agent_claims import CLAIM_UNAVAILABLE, ManagedSessionRefused, StepClaimRevoked

    if isinstance(exc, SessionRuntimeInfrastructureFailure):
        return False
    if isinstance(exc, StepClaimRevoked):
        return exc.code != CLAIM_UNAVAILABLE
    return isinstance(exc, (*_EXPECTED_START_REFUSALS, ManagedSessionRefused))


#: Track C7 (@delegation MVP) — depth-1 only. A session already at this
#: ``LiveSession.delegation_depth`` (i.e. itself a delegate target) may not
#: delegate further.
_MAX_DELEGATION_DEPTH = 1


def _default_origin_for_surface(surface, agent_id: str | None = None) -> str | None:
    if surface == Surface.SLACK_THREAD:
        return "slack_routed" if agent_id else "slack_thread"
    if surface == Surface.SLACK_DM:
        return "slack_dm"
    if surface == Surface.TEAMS_THREAD:
        return "teams_thread"
    return "teams_dm" if surface == Surface.TEAMS_DM else None


#: Frame types that carry the turn's id to the client (spec 3.2). Only the
#: frames a reader can act on: the client needs the id to send feedback about
#: an answer (3.5) and to group a turn's cards, and a `token` frame carries it
#: too so a client that renders streaming text can attribute it before the
#: assistant frame lands. Envelope-only frames (ready, session_renamed,
#: approval cards) are left alone — they are not part of a turn's output.
_TURN_FRAME_TYPES = frozenset(
    {
        "assistant_message",
        "tool_call",
        "tool_result",
        "error",
        "done",
        "token",
        "cancelled",
        "confirmation_required",
    }
)

_RUN_BINDINGS_MAX = 256
_RUN_END_FRAME_TYPES = frozenset({"run_progress", "run_end"})
_DENIED_TOOL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}")


def _write_tool_denied_audit(*, details: dict[str, Any], **kwargs: Any) -> None:
    if details.get("run_id") is None and details.get("turn_id") is not None:
        from src.repositories import agent_runs_repo

        with contextlib.suppress(Exception):
            details["run_id"] = agent_runs_repo().run_id_for_turn(details["session_id"], details["turn_id"])
    write_audit(details=details, **kwargs)


#: How a turn's outcome ratchets when several frames in one turn have an
#: opinion (see ``ChatManager._note_turn_outcome``). A cancel is the loudest
#: — the user asked for it and expects to see it named — then a budget stall
#: (the turn is parked, not finished), then an error, and ``completed`` last
#: as the "nothing notable happened" floor.
_TURN_OUTCOME_RANK: dict[str, int] = {"completed": 0, "error": 1, "budget": 2, "cancelled": 3}

#: Runner frames that can move a session between status states — the pump
#: re-publishes after handling each of them (``ChatManager._publish_status``
#: is a no-op when nothing actually changed).
_STATUS_FRAME_TYPES = frozenset(
    {
        "approval_request",
        "approval_resolved",
        "question_request",
        "question_resolved",
        "assistant_message",
        "done",
        "cancelled",
        "confirmation_required",
        "error",
    }
)

#: Bounded wait for a delegated agent's turn to complete
#: (``ChatManager.handle_delegation``). Kept comfortably under the idle-turn
#: watchdog's default ``AGNES_TURN_IDLE_SECONDS`` (300s, ``app/chat/runner.py``)
#: so a delegation that runs long degrades on its OWN bound rather than
#: tripping the delegating turn's idle-timeout error.
_DELEGATION_TIMEOUT_S = 180


def _resolve_delegation_target(
    chat_id: str, caller_user_id: str, ref: str, exclude_id: str | None
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    return resolve_runnable_agent(
        caller_user_id, ref, exclude_id=exclude_id, owned_only=session_audience.is_private(chat_id)
    )


def _exchange_consult_verdict(chat_id: str, target_slug: str, caller_user_id: str) -> str | None:
    try:
        from src.agent_exchanges.service import consult_verdict

        return consult_verdict(chat_id, target_slug, caller_user_id)
    except Exception:
        logger.warning("agent exchange: consult check failed for %s", chat_id, exc_info=True)
        return "consult_check_failed"


@dataclass
class SinkEntry:
    """One output target for a live session's frames. Duck-typed sink:
    a web WebSocket or a SlackSinkBridge — both expose ``send_json`` and
    ``close``. ``participant_email`` attributes the sink to a principal so
    teardown can drop exactly one sink."""

    participant_email: str
    sink: object


def _private_safe_args_hash(frame: dict) -> str | None:
    from src.artifacts.recent_opens import is_private_history_tool

    if is_private_history_tool(frame.get("tool")):
        return None
    return hash_args(frame.get("args", {}))


def _producer_stamp(frame: dict) -> float | None:
    """The frame's ``emitted_at`` — a monotonic reading from the clock of
    whichever process built the frame — or ``None`` when absent or not a
    number. Only ever used as a DIFFERENCE between two frames of the same
    producer; never compared with this process's clock."""
    value = frame.get("emitted_at")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


@dataclass
class LiveSession:
    chat_id: str
    user_email: str
    state: SessionState
    handle: SandboxHandle | None
    started_at: datetime
    last_activity: datetime
    # Surface the session was created on (web / slack_dm / slack_thread) —
    # carried onto emitted chat.message usage events so telemetry can slice
    # chat activity per surface without a chat_sessions join.
    surface: str = Surface.WEB.value
    crash_count: int = 0
    restart_count: int = 0
    turn_sandbox_restarts: dict[str, int] = field(default_factory=dict)
    cancel_event: asyncio.Event = field(default_factory=asyncio.Event)
    tasks: list[asyncio.Task] = field(default_factory=list)
    # Latest pump-subprocess-to-ws task. Each crash respawn replaces this
    # (and removes the previous one from `tasks`) so the per-session task
    # list does not grow unboundedly across crashes.
    current_pump: asyncio.Task | None = None
    # Latest crash-respawn wait task (_wait_for_exit_and_respawn). A co-session
    # leave (_respawn_co_runner) cancels this BEFORE killing the old handle and
    # starts a fresh one bound to the new session_dir — otherwise the running
    # wait task would observe the intentional kill as a crash and respawn a
    # second time (double-respawn race).
    current_wait: asyncio.Task | None = None
    # Set to True once an auto-title task has been scheduled for this
    # session — guarantees we only fire Haiku once per live session
    # even if the user sends a second turn while the first one is
    # still in-flight.
    auto_title_started: bool = False
    # Output sinks the runner's frames fan out to. One SinkEntry per
    # attached principal (web WS or SlackSinkBridge). The primary sink is
    # seated by attach(); add_sink() appends late joiners (co-drive, 5b).
    sinks: list[SinkEntry] = field(default_factory=list)
    # Frames of the in-progress turn (token/tool_call/...), replayed to
    # late-seated sinks and persisted as an interrupted message on forced
    # death. Cleared when the turn's assistant_message lands.
    turn_buffer: list[dict] = field(default_factory=list)
    live_activity: dict | None = None
    #: Approval decisions that arrived BEFORE the ``tool_call`` they are
    #: about, keyed by ``tool_use_id``. The native runner's gate resolves
    #: inside the SDK's PreToolUse callback while the turn loop is handing
    #: the same call out as a ``tool_call`` frame; a human answering takes
    #: seconds, so the call is almost always buffered first, but a gate that
    #: resolves instantly (a remembered "allow for session", the unattended
    #: answer) races it. Held here, the decision is stamped onto the call
    #: when it lands. Per turn, like ``turn_buffer`` — cleared with it.
    unpaired_approvals: dict[str, str] = field(default_factory=dict)
    unpaired_timeout_actions: dict[str, str] = field(default_factory=dict)
    #: Approval cards raised but not yet answered, keyed by request_id.
    #: Deliberately NOT in turn_buffer: that is a per-turn replay buffer
    #: with a seq watermark, and a pending approval outlives its turn
    #: (the tool stays suspended until a human answers or the gate times
    #: out). Holding it there pinned the watermark to an old moment and
    #: made a reconnect skip everything said since (review on #1145).
    #: Cleared on respawn: the request_id belongs to the dead runner.
    pending_approvals: dict = field(default_factory=dict)
    prompt_free_approvals: set = field(default_factory=set)
    slack_post_approvals: dict[str, str] = field(default_factory=dict)
    critical_approvals: set = field(default_factory=set)
    critical_consents: set = field(default_factory=set)
    sharing_approvals: set = field(default_factory=set)
    critical_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    artifact_states_told: dict = field(default_factory=dict)
    memory_notes_told: dict = field(default_factory=dict)
    brain_page_told: bool = False
    standing_instructions_version: str | None = None
    own_settings_version: str | None = None
    settings_card_outcomes_told: dict = field(default_factory=dict)
    tool_set_fingerprint: str | None = None
    artifact_ids_seen: list = field(default_factory=list)
    #: Question cards (AskUserQuestion round-trip) raised but not yet
    #: answered, keyed by request_id. Same lifecycle rules as
    #: ``pending_approvals`` — outside the turn buffer, replayed to newly
    #: seated sinks, retired on respawn — kept as a separate dict because
    #: retirement and unattended-resolution must broadcast/deliver
    #: question-typed frames, not approval-typed ones.
    pending_questions: dict = field(default_factory=dict)
    #: The most recent ``confirmation_required`` frame (tool-call-budget
    #: stall) not yet cleared by a resuming user message, or ``None``. Same
    #: replay/renotify treatment as ``pending_approvals`` — a sink that
    #: attaches or loses its only capable peer while the turn is still
    #: parked must see/hear about it — but unkeyed: the runner only ever
    #: has one turn (and so one budget stall) in flight at a time, unlike
    #: approval/question cards which can have several outstanding. No
    #: "resolved" counterpart exists (review on #2460): the stall
    #: ends when the user's next message reaches the runner, not through a
    #: decision frame, so this is simply cleared rather than retired with a
    #: broadcast.
    pending_confirmation: dict | None = None
    #: ``chat.tool_call`` audit rows waiting for their ``tool_result``, keyed
    #: by ``tool_use_id`` → ``(perf_counter at the call frame's arrival, the
    #: producer's own ``emitted_at`` stamp or None, params)``.
    #: The row is written when the result arrives so it can carry the
    #: tool's measured duration (``_audit_tool_call_finished``); whatever is
    #: still here at turn end / kill / pump exit is written without one
    #: (``_flush_pending_tool_audits``) so the attempt is never lost.
    pending_tool_audits: dict[str, tuple[float, float | None, dict]] = field(default_factory=dict)
    turn_in_flight: bool = False
    turn_started_mono: float = 0.0
    #: Set the instant the ``error``-frame handler persists a
    #: ``human_input_timeout`` interrupted-notice row for the turn currently
    #: in flight (#2834 / TEAG-215) — BEFORE ``done``/``assistant_message``
    #: clear ``turn_in_flight``. A ``kill()`` racing that window (an explicit
    #: session delete, ``all_participants_left``, ``server_shutdown``, ...)
    #: still finds ``turn_in_flight`` true and would otherwise persist a
    #: SECOND interrupted-notice row for the same turn via ``_partial_save``;
    #: this flag is what lets ``_partial_save`` recognize the notice is
    #: already on disk and skip the duplicate write. Reset wherever a new
    #: turn starts (``turn_in_flight`` set back to ``True``) and wherever a
    #: turn completes normally (``assistant_message``/``done`` clearing
    #: ``turn_in_flight`` to ``False``), so a later, unrelated turn on the
    #: same session starts clean.
    turn_interrupted_notice_persisted: bool = False
    turn_interrupted_notice_frames: int = 0
    #: Observability (spec 3.2). The id minted for the turn currently in
    #: flight — stamped onto every frame the turn broadcasts, written to
    #: ``usage_turns.turn_uuid``, and published under ``chat:turn:{id}`` so
    #: the broker can attribute the completions it forwards to this turn.
    #: Survives the turn's end: the next delivery replaces it.
    #:
    #: This is the LAST DELIVERED turn, not necessarily the one the runner is
    #: executing: the runner runs user messages in order and holds back one
    #: that arrives mid-turn, so a message delivered while another turn is
    #: still running moves this id ahead of the runner. Anything that must
    #: name the turn actually running reads ``turns_undone`` instead.
    turn_id: str | None = None
    #: The turns delivered to the CURRENT runner whose ``done`` has not come
    #: back yet, oldest first. Every runner (``runner.py``,
    #: ``kai_engine_provider.py``) answers each ``user_msg`` with exactly one
    #: ``done``, in delivery order, so the head is the turn the runner is
    #: EXECUTING and the rest are queued behind it. Frame labels, a
    #: turn-targeted cancel and the one-delegation-per-turn budget key on the
    #: head; emptied whenever the runner is replaced (``_install_runner``).
    turns_undone: deque[str] = field(default_factory=deque)
    completed_turn_seen: bool = False
    owner_generation: int | None = None
    owner_renewed_at: float = 0.0
    durable_turns: set[str] = field(default_factory=set)
    quiescing: bool = False
    fenced: bool = False
    #: The open ``agnes.chat.turn`` span, or ``None`` between turns (and
    #: whenever OTLP export is off — then it is a non-recording stub).
    turn_span: Any = None
    turn_tool_calls: int = 0
    #: Tool spans opened but not yet closed by their ``tool_result``, keyed
    #: on the tool-use id. Drained when the turn closes, so a turn that ends
    #: with a tool still running still exports the tool's span.
    turn_tool_spans: dict[str, Any] = field(default_factory=dict)
    #: The ``kind`` of this turn's error frame, if one arrived — the turn
    #: span's status. A label, never the message.
    turn_error_kind: str | None = None
    #: That error frame's message, kept in memory only (never exported) so a
    #: headless continuation that attaches after the turn ended can still
    #: report the cause (``app/chat/headless.py``). Reset with the kind.
    turn_error_message: str | None = None
    #: How many of this turn's approval requests ``_resolve_if_unattended``
    #: auto-denied because no client could ever answer them (``Surface.API``
    #: with nobody watching). Counted rather than a flag: the number itself
    #: is worth showing. Reset with the rest of the per-turn bookkeeping so a
    #: stale count from a PRIOR turn on the same session can never leak into
    #: this one's close.
    turn_unattended_denials: int = 0
    #: The first denied tool's name, kept for the close (``app/chat/
    #: headless.py`` -> ``app/chat/agent_run_close.py`` /
    #: ``app/api/agent_runtime.py``), which demotes an otherwise-``succeeded``
    #: run to ``needs_attention`` (``src.agent_runs.unattended_denial_
    #: outcome``) so the owner can tell a clean answer from one that worked
    #: around a refusal it never got to weigh in on.
    turn_unattended_denied_tool: str | None = None
    #: The open ``agent_runs`` row this turn is being recorded as (#2594),
    #: or ``None`` when the turn opens none — a session with no agent, the
    #: ``api`` surface (whose runs ``app/api/agent_runtime.py`` already
    #: records), or a DuckDB-backed instance where the table does not
    #: exist. Taken off the session by ``_close_turn``, which is what makes
    #: the close idempotent across the ``assistant_message`` + ``done``
    #: pair that both end one turn.
    turn_run: ChatRun | None = None
    run_bindings: dict[str, str] = field(default_factory=dict)
    tool_denials_by_turn: dict[str | None, int] = field(default_factory=dict)
    deferred_turn_opens: dict[str, tuple[str | None, str, str | None]] = field(default_factory=dict)
    #: The last ``(state, outcome)`` pair published on the owner's session
    #: status channel (see ``app/chat/session_status.py``), or ``None``
    #: before the first publish. Change detection lives here rather than in
    #: the coordination store: ``assistant_message`` and the ``done`` that
    #: follows it both end the turn, and a consumer must see ONE
    #: idle/completed frame, not two.
    last_published_status: tuple[str, str | None] | None = None
    #: The status payload a coordination outage kept from going out, retried
    #: verbatim (same ``at``) by the next ``_publish_status`` for the same
    #: pair — so a frame that did reach a browser before the snapshot write
    #: failed is re-sent byte-identical, never as a "new" transition.
    pending_status_payload: dict | None = None
    #: What ended the turn currently in flight (or the last one), when that
    #: cannot be recovered from the state the turn leaves behind: a cancel
    #: (``cancelled``) and a tool-call-budget stall (``budget``) are both
    #: announced by a frame and then forgotten, unlike an error, which
    #: ``turn_error_kind`` still carries at ``done``. Reset with the rest of
    #: the per-turn bookkeeping when the next turn is delivered.
    last_turn_outcome: str | None = None
    #: Track C7 (@delegation MVP) — depth-1 guard. 0 for an ordinary,
    #: user-driven session; 1 for a session ``ChatManager.handle_delegation``
    #: created as a delegate target, so that a delegate-target session can
    #: never itself delegate further. Every construction site derives it
    #: from the session row via ``ChatManager._delegation_depth_of`` — never
    #: a spawn-time default — so a rebuild (restart, resume, takeover)
    #: cannot reset a child to 0.
    delegation_depth: int = 0
    #: The agent profile this session runs as (``chat_sessions.agent_id``),
    #: or ``None`` for a session with no agent. Read by
    #: ``_resolve_if_unattended`` to look up the owner's unattended tool
    #: approvals (``app/chat/tool_approvals.py``); set from the session row
    #: at every construction site, never from client input.
    agent_id: str | None = None
    approvals_shadowed: bool = False
    #: The session row's ``profile`` slug, carried here so the seams that
    #: only hold a LiveSession (delegation, unattended approvals, the
    #: delivery boundary) can tell an ``artifact-companion`` apart without
    #: a repository read. None for an unprofiled session.
    profile: str | None = None
    runner_generation: int = 0
    confirmed_runtime: tuple[SandboxHandle, int, int | None, int, str | None] | None = None
    runner_protocol_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    copilot_preparation_allowed: bool = False
    expected_runner_protocol: int | None = None
    fixed_credentials_ready: asyncio.Event = field(default_factory=asyncio.Event)
    ticket_refresh_at: float | None = None
    routing_ready: asyncio.Event = field(default_factory=asyncio.Event)
    copilot_routed_turns: set[str] = field(default_factory=set)
    #: An ``artifact-companion`` session's pin fingerprint as of the persona
    #: its runner was spawned with (``CompanionResolution.pin_fingerprint``).
    #: The delivery boundary compares it with the CURRENT one and respawns
    #: fresh when the pinned agent's instructions moved (B7). ``None`` means
    #: "adopt the current one without respawning" (a live built without a
    #: spawn); ``""`` is "unknown or unpinned" — a post-restart resume sets it,
    #: so a pinned session then respawns on its first turn rather than run
    #: a persona nobody can vouch for.
    companion_fingerprint: str | None = None
    #: Whether this is an artifact-bound conversation — an
    #: ``artifact-companion``, or an ``artifact-discuss`` row carrying a
    #: stored binding (``app/chat/artifact_chat.py::is_artifact_bound``).
    #: Set from the session ROW at every construction site; every per-turn
    #: gate, the continuation gate, the delegation refusal and the pin
    #: freshness check key on this, never on the slug alone. A companion is
    #: bound by construction (``__post_init__``), so a live built with only
    #: its slug is never mistaken for an unbound one.
    artifact_bound: bool = False
    #: Track C7 — one delegation per turn. Set the moment a delegation
    #: request clears the depth guard (``handle_delegation``); reset when
    #: the next turn starts EXECUTING — a delivery onto an idle runner, or
    #: the ``done`` that lets a queued turn run — never merely when a message
    #: is delivered behind a turn that is still running.
    delegated_this_turn: bool = False
    #: Fingerprint of the agent execution profile's runner-env overrides as
    #: of the last turn boundary (see ``_native_agent_exec_fingerprint`` /
    #: ``_refresh_native_exec_profile``) — ``_NATIVE_FP_UNSET`` until the
    #: first turn boundary after a spawn or respawn establishes it as a
    #: baseline. Meaningless (never read) for a kai-engine-backed session or
    #: an agent-less one. Devin review on #2787, "native session limits
    #: remain stale".
    native_exec_fingerprint: str | None = _NATIVE_FP_UNSET
    #: Serializes the profile-freshness check + respawn above across
    #: concurrent turn deliveries (co-drivers landing at once) — deliberately
    #: its OWN lock, never ``_stdin_lock``: the respawn awaits
    #: ``_push_ticket_frame``, which takes ``_stdin_lock`` itself, and
    #: ``asyncio.Lock`` is not reentrant.
    native_profile_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    # Linger task: fires _linger_then_pause after the last sink detaches.
    linger_task: asyncio.Task | None = None
    # Session workdir; set at spawn/resume so helpers can access it.
    session_dir: Path | None = None
    # Active-time accounting for max_session_seconds (Task 9).
    # active_since: monotonic timestamp when this spawn/resume made the session
    # ACTIVE. Pause folds (now - active_since) into active_seconds_accum and
    # resets active_since. Resume/spawn resets active_since to now.
    active_seconds_accum: float = 0.0
    active_since: float = field(default_factory=time.monotonic)
    # Serializes the stdin write+drain pair so two participants' concurrent
    # turns can never interleave partial JSON lines on the shared stdin
    # (spec §6.2).
    _stdin_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    # Serializes ChatManager._resume_live for this session. _resume_live is
    # reachable from THREE concurrent call sites — attach() (WS reconnect),
    # send_user_message's direct-owner path, and _inbound_consumer_loop
    # (woken by another gateway's publish_inbound even while this session is
    # PAUSED) — so two callers can race a single PAUSED session with no
    # synchronization between them: both would spawn/resume a sandbox, one
    # of the two resumed/spawned sandboxes is never referenced again (a
    # leaked, still-billable resource), and the orphaned loser's pump/wait
    # tasks are never cancelled. See _resume_live's docstring for the full
    # mechanism and why acquiring this lock cannot deadlock.
    #
    # This lock only ever guards a session that ALREADY has a LiveSession
    # object in this process. Cross-gateway takeover (wave-2F task 5,
    # ChatManager._takeover_foreign_session) races a DIFFERENT window — a
    # WS connect for a chat_id this process has never seen before — where
    # no LiveSession exists yet to hang a lock off of, so it is guarded by
    # a separate `ChatManager._takeover_locks` entry instead. Once the
    # takeover completes and this LiveSession is registered, any further
    # PAUSED->ACTIVE resume on it goes through the normal _resume_lock path
    # above like any other session.
    _resume_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    # Serializes _broadcast's stamp+send critical section per session. 9
    # call sites can invoke _broadcast for the SAME LiveSession from
    # different asyncio Tasks (e.g. two co-drive participants' turns landing
    # concurrently, or a crash-respawn `ready` racing the pump task) — the
    # seq stamp itself is atomic, but the `await sink.send_json(...)` right
    # after it is an unprotected yield point, so without this lock a
    # higher-seq frame from one Task can win the race and reach a sink
    # before an in-flight lower-seq frame from another Task, breaking the
    # "seq order == delivery order" invariant the future replay mechanism
    # (wave-2F task 3) depends on. Holding this lock across the whole
    # stamp+send loop also incidentally fixes a pre-existing hazard:
    # Starlette's ``WebSocket.send_json`` is not safe to call concurrently
    # on the same socket from two Tasks. Uncontended in the common
    # single-flow case, so this has no observable effect on memory-mode
    # tests.
    _broadcast_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    #: Orders "read the persisted title, then broadcast it" (``announce_title``)
    #: so two overlapping renames can never deliver the older name last.
    _title_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    # Inbound-stream consumer task (wave-2F task 4, app.chat.inbound): feeds
    # chat-in:{chat_id} entries published by OTHER gateways into this
    # session's local runner stdin. Started once per LiveSession object
    # (_spawn_live / _resume_from_row) and deliberately kept OUT of `tasks`
    # (which pause/crash-respawn reset wholesale via `live.tasks = [...]`,
    # see _pause_live/_resume_from_row/_wait_for_exit_and_respawn) — it must
    # keep running across pause/resume so a message published by another
    # gateway while this session happens to be PAUSED is still noticed and
    # triggers a resume, mirroring send_user_message's direct-call path.
    # Cancelled only in kill().
    inbound_task: asyncio.Task | None = None
    # Highest inbound-stream seq already delivered to this session's runner
    # (wave-2F task 4) — the ordering/dedup cursor for
    # ChatManager._inbound_consumer_loop. Lives on the LiveSession object
    # (not the coordination backend) so an in-process respawn resumes
    # exactly where it left off. A brand-new LiveSession starts at 0, and
    # the consumer loop SEEDS the cursor from the current chat-in-seq
    # counter before its first read (wave-2F final review F3): the
    # chat-in:{chat_id} stream retains up to STREAM_MAXLEN
    # already-delivered entries, so a cross-gateway takeover
    # (_takeover_foreign_session) or post-restart resume that read from 0
    # would re-feed every retained user message to the fresh runner
    # (duplicate LLM answers) and RE-EXECUTE retained control entries (a
    # stale kill would tear the fresh session right back down). The seed
    # trades that for a narrow at-most-once window across an ownership
    # change — see _inbound_consumer_loop's seeding comment.
    inbound_last_seq: int = 0
    run_for_turn: dict[str, str] = field(default_factory=dict)
    cancel_teardown_pending: bool = False
    stop_teardown_pending: bool = False
    stop_strand_warned: bool = False
    stop_teardown_verified: bool = False
    turns_opened: int = 0
    turn_opened_at: float | None = None
    turn_is_first: bool = False
    turn_first_token_observed: bool = False
    turn_first_token_ms: int | None = None
    turn_model_start_seconds: float | None = None
    turn_outcome: str | None = None
    turn_last_assistant: dict | None = None
    turn_sender_email: str | None = None
    sp_links_user: bool = True
    channel_seat: bool = False
    provider_kind: str = "docker"

    def __post_init__(self) -> None:
        if self.profile == ARTIFACT_COMPANION_SLUG:
            self.artifact_bound = True
        if str(getattr(self.handle, "sandbox_id", "")).startswith(COMPUTER_SANDBOX_PREFIX):
            self.provider_kind = "computer"


#: ``approval_resolved`` decisions worth keeping on the tool row. ``cancelled``
#: is not one: it means the turn ended before anyone answered, which the
#: card's own retirement already says and the tool row has nothing to add to.
_RECORDED_APPROVAL_DECISIONS = frozenset({"allow", "allow_session", "deny", "timeout", runner.UNATTENDED})

#: Bound on one stdin delivery of an approval decision / question answer.
#: These writes run on an HTTP route's own event loop; `await drain()` against
#: a sandbox whose pipe is full blocks it for as long as the peer stays stuck,
#: so a decision nobody can deliver must cost 5 seconds, not the request
#: (spec Decision 3). `write()` fills the transport buffer synchronously, so
#: the frame is never torn — but a `wait_for` cancellation on `drain()` does
#: NOT mean the frame never went anywhere. The docker writer
#: (`DockerSandboxHandle`'s `_StdinWriter.drain`) clears its own buffer and
#: hands the bytes to `send_stdin(...)` BEFORE awaiting the sidecar's
#: response, so a cancelled `drain()` can leave that POST in flight — already
#: received and applied by the sandbox — with nothing left here to retry.
#: `FAILED` on timeout therefore means "not confirmed within the bound", not
#: "did not happen": a caller must treat the card as unresolved-until-a-
#: resolution-event (`approval_resolved`/`question_resolved`), never retry
#: the same decision blindly on a `FAILED` outcome.
_STDIN_DELIVERY_TIMEOUT_S = 5.0

#: The three decisions a human can make on an approval card. Shared by
#: `deliver_approval_decision` (below), the WS `approval_decision` frame
#: handler (`app/api/chat.py`), and the `POST .../approvals/{id}` route
#: body validator (`app/api/agent_sessions.py`) — one vocabulary, imported
#: everywhere it is checked, so the three copies cannot drift. This module
#: already imports `runner`, so it is an alias rather than a second literal
#: tuple (final review Minor 11) — `runner.APPROVAL_DECISIONS` stays the
#: one place the values are written; the CLI's own copy is legitimately
#: separate since it cannot import `app/`.
APPROVAL_DECISIONS = runner.APPROVAL_DECISIONS


_LOGIN_SCRUBBED_FRAMES = frozenset({"tool_result", "assistant_message", "tool_call"})
_LOGIN_SCRUB_CACHE_SECONDS = 5.0


def computer_browser_env(computer: dict, agent_id: str | None = None) -> dict[str, str]:
    from src.computers.config import browser_enabled

    if not browser_enabled():
        return {}
    sites = [str(site) for site in computer.get("allowed_origins") or [] if str(site).strip()]
    env = {"AGNES_COMPUTER_BROWSER": "1", "AGNES_COMPUTER_ID": str(computer["id"])}
    if sites:
        env["AGNES_COMPUTER_ALLOWED_SITES"] = ";".join(sites)
    if sites:
        from urllib.parse import quote

        from app.auth.public_url import shareable_origin

        env["AGNES_COMPUTER_SITES_LINK"] = (
            f"{shareable_origin() or ''}/computers?computer={quote(str(computer['id']), safe='')}"
        )
    from src.computers.logins import extension_env

    env.update(extension_env(computer))
    if "AGNES_COMPUTER_LOGIN_TOKEN" in env:
        from src.computers.screens import profile_key

        env["AGNES_COMPUTER_SCREENS"] = "1"
        env["AGNES_COMPUTER_PROFILE"] = profile_key(agent_id)
        if agent_id:
            env["AGNES_COMPUTER_AGENT_ID"] = str(agent_id)
    return env


class DeliveryOutcome(StrEnum):
    """What the manager OBSERVED while routing one human answer.

    Never a claim that the decision was applied: the manager cannot prove a
    runner is still parked on that request, and the answer routes say so
    (`delivered` is acceptance, not application — spec Decision 4).
    """

    #: Written to the owning runner's stdin and drained.
    ACCEPTED_LOCAL = "accepted_local"
    #: Handed to the inbound control stream for the gateway that owns the session.
    PUBLISHED = "published"
    #: No live runner here and no other gateway owns the session — the pending
    #: request died with it.
    NO_DESTINATION = "no_destination"
    #: A destination existed and the write/publish was not confirmed within
    #: `_STDIN_DELIVERY_TIMEOUT_S`, or the destination rejected the id outright
    #: (see `Delivery.reason`). NOT a claim that nothing happened — the docker
    #: sandbox's stdin writer clears its buffer and posts to the sidecar
    #: before awaiting the response, so a timed-out write can already be
    #: applied. Treat the card as unresolved-until-a-resolution-event, never
    #: retry blindly on this outcome.
    FAILED = "failed"


class Delivery(NamedTuple):
    """`DeliveryOutcome` plus the optional machine-readable reason a FAILED
    outcome carries (`"unknown_request"` — spec Decision 5)."""

    outcome: DeliveryOutcome
    reason: str | None = None

    @property
    def delivered(self) -> bool:
        return self.outcome in (DeliveryOutcome.ACCEPTED_LOCAL, DeliveryOutcome.PUBLISHED)


_ACTIVITY_RETIRING_FRAME_TYPES = frozenset(
    {
        "token",
        "tool_call",
        "tool_result",
        "assistant_message",
        "done",
        "error",
        "cancelled",
        "approval_request",
        "question_request",
        "confirmation_required",
    }
)


def _bounded_change(decision: str, change: str) -> str:
    return change.strip()[: runner.PLAN_CHANGE_MAX_CHARS] if decision == "deny" else ""


def _approval_fingerprint(decision: str, change: str) -> str:
    canonical = json.dumps([decision, _bounded_change(decision, change)])
    return hashlib.sha256(canonical.encode()).hexdigest()


def _question_fingerprint(clean: dict | None, dismissed: bool) -> str:
    canonical = json.dumps([None if dismissed or clean is None else clean, dismissed or clean is None], sort_keys=True)
    return hashlib.sha256(canonical.encode()).hexdigest()


def _record_approval_on_tool_call(turn_buffer: list, frame: dict) -> bool:
    """Stamp a resolved approval's decision onto the buffered ``tool_call`` it
    was about, so the transcript keeps a trace of it.

    Approval cards are deliberately NOT persisted (they live outside the turn
    buffer — see ``LiveSession.pending_approvals``), so until now a reload
    showed a turn's tool rows with no sign that a human had approved or denied
    any of them; only the audit log knew (issue #2161). The engine provider's
    ``request_id`` IS the tool call's id, so the pairing is exact: the buffered
    ``tool_call`` frame gains ``approval``, ``build_message_parts`` copies it
    onto the persisted part, and the web client draws the same
    "approved by you" note live and on reload. A call the provider let through
    on an earlier "Allow for session" arrives the same way (its resolution is
    marked ``remembered``), so those rows say so too instead of looking
    ungated.

    The native runner's own ``appr-…`` request ids are unrelated to tool
    ids, which is why NO decision taken in a docker-provider session was
    ever recorded here — #2161 fixed the engine path and the native one
    silently kept recording nothing. Its frames now carry the CLI's
    ``tool_use_id`` alongside the request id, so pair on that when it is
    there and fall back to ``request_id`` for the engine provider. A key
    that matches no buffered call records nothing HERE — the row cannot
    claim a decision it cannot pair — and the caller decides whether to hold
    it for a call still on its way (``_hold_unpaired_approval``).

    Returns True when the decision landed on a buffered call.
    """
    key = str(frame.get("tool_use_id") or frame.get("request_id") or "")
    decision = frame.get("decision")
    if not key or decision not in _RECORDED_APPROVAL_DECISIONS:
        return False
    for buffered in reversed(turn_buffer):
        if buffered.get("type") == "tool_call" and str(buffered.get("tool_use_id") or "") == key:
            buffered["approval"] = decision
            return True
    return False


def _hold_unpaired_approval(unpaired: dict[str, str], frame: dict) -> None:
    """Keep a decision whose ``tool_call`` has not arrived yet.

    Only a frame carrying ``tool_use_id`` is held: that is the native
    runner, whose gate can resolve before its call is buffered (see
    ``LiveSession.unpaired_approvals``). An engine-provider frame pairs on
    ``request_id`` and its call always precedes the card, and an id-less
    native frame (fake agent, an SDK that passed none) has nothing that
    could ever pair with it — holding either would only accumulate.
    """
    key = str(frame.get("tool_use_id") or "")
    decision = frame.get("decision")
    if key and decision in _RECORDED_APPROVAL_DECISIONS:
        unpaired[key] = decision


def _apply_unpaired_approval(unpaired: dict[str, str], frame: dict) -> None:
    """Stamp a held decision onto the ``tool_call`` it was waiting for.

    Runs BEFORE the frame is broadcast, so the live card is drawn with its
    decision already on it (the web client reads ``frame.approval`` for a
    live call exactly as it does for a replayed one) and the buffered copy
    persists it — one stamp covers both.
    """
    decision = unpaired.pop(str(frame.get("tool_use_id") or ""), None)
    if decision is not None:
        frame["approval"] = decision


#: `ChatManager.cancel`'s outcomes. `turn_changed` is the one a caller has to
#: reason about: the session moved on to a different turn, so nothing was
#: cancelled and nothing should be retried.
CANCEL_LOOKUP_FAILED = "cancel_lookup_failed"
CANCEL_DELIVERED = "delivered"
STOP_RECONNECT_CLOSE_CODE = 1012
CANCEL_TURN_CHANGED = "turn_changed"
CANCEL_PUBLISHED = "published"
CANCEL_NO_RUNNER = "no_runner"
CANCEL_NOT_RUNNING = "not_running"


def _turn_user_text(recent_messages: list[Any], turn_id: str | None) -> str | None:
    users = [m for m in recent_messages if getattr(m, "role", None) == "user"]
    if not users:
        return None
    if turn_id:
        for m in users:
            if getattr(m, "turn_id", None) == turn_id:
                return m.content
    if all(getattr(m, "turn_id", None) is None for m in users):
        return users[0].content
    return None


def _outstanding_turn_ids(live: LiveSession) -> list[str]:
    turns = list(live.turns_undone)
    if live.turn_in_flight and live.turn_id and live.turn_id not in turns:
        turns.append(live.turn_id)
    return turns


def _executing_turn_id(live: LiveSession) -> str | None:
    """The turn ``live``'s runner is executing: the oldest delivered turn
    whose ``done`` has not come back (``LiveSession.turns_undone``). With
    nothing outstanding it is the last delivered turn, as before — the one
    whose frames can still trickle in after its ``done``."""
    return live.turns_undone[0] if live.turns_undone else live.turn_id


def _approval_attended(live: LiveSession) -> bool:
    """True when some attached sink can actually answer an approval request.

    Attendance is a property of the sinks attached RIGHT NOW, not of the
    session's origin surface and not of the moment a request was raised — so
    it is derived here on every read rather than trusted from a frame's stamp.
    The web WebSocket wrapper is the only transport that both draws the card
    and carries a decision back; everything else is push-only until it
    implements both halves.
    """
    return any(getattr(e.sink, "supports_approvals", False) for e in live.sinks)


#: Push-only sinks (the Slack bridge) advertise a poster method per card
#: kind; the fan-out looks the right one up by the request frame's type so an
#: approval nudge, a question nudge and a tool-call-budget nudge each get
#: their own copy.
_CARD_POSTER_ATTR = {
    "approval_request": "_post_approval_request",
    "question_request": "_post_question_request",
    "confirmation_required": "_post_confirmation_required",
}


class _HarvestGate:
    """Per-session mutex for ``ChatManager.harvest_session_now``, with a
    waiter refcount so the registry entry can be dropped the moment the last
    caller leaves (a plain ``not lock.locked()`` check after release would
    race a woken-but-not-yet-resumed waiter into a SECOND lock object for the
    same session — exactly the concurrency this gate exists to prevent)."""

    __slots__ = ("lock", "waiters")

    def __init__(self) -> None:
        self.lock = asyncio.Lock()
        self.waiters = 0


def _delegation_link(delegated_from: str | None, private: bool) -> dict:
    link: dict = {}
    if delegated_from is not None:
        link["delegated_from"] = delegated_from
    if private:
        link["private"] = True
    return link


def _release_late_claim(future: asyncio.Future) -> None:
    if future.cancelled() or future.exception() is not None:
        return
    claim = future.result()
    if claim is None:
        return
    released = asyncio.get_running_loop().run_in_executor(None, claim.release)
    released.add_done_callback(_log_late_release)


def _log_late_release(future: asyncio.Future) -> None:
    if not future.cancelled() and future.exception() is not None:
        logger.warning("releasing a late cancel claim failed", exc_info=future.exception())


def _step_read_tool(live: Any, frame: dict) -> str | None:
    from src.agent_action_policy import is_workflow_step_session
    from src.workflows.agent_claims import admitted_read_tool

    if not is_workflow_step_session(live):
        return None
    return admitted_read_tool(live.chat_id, frame.get("tool"))


def _counts_as_answer(interrupted_reason: str, message: dict[str, Any]) -> bool:
    from app.chat.headless import _answered_before_failure

    calls = message.get("tool_calls") or []
    marker = next((c for c in calls if isinstance(c, dict) and c.get("interrupted")), {})
    return _answered_before_failure({**marker, "reason": interrupted_reason}, message.get("content"))


class ChatManager:
    def __init__(
        self,
        *,
        provider: SandboxProvider,
        workdir_mgr: WorkdirManager,
        repo: ChatRepository,
        config: ChatConfig,
        computer_provider: ComputerSandboxProvider | None = None,
    ) -> None:
        self._provider = provider
        self._computer_provider = computer_provider
        self._computer_notices: dict[str, str] = {}
        self._login_scrub_computers: dict[str, str] = {}
        self._login_scrub_cache: dict[str, tuple[float, list[str]]] = {}
        self._workdir_mgr = workdir_mgr
        self._repo = repo
        self._config = config
        self._live: dict[str, LiveSession] = {}
        self._computer_spawns: set[str] = set()
        self._idle_task: asyncio.Task | None = None
        #: Set by :meth:`shutdown` before it snapshots the live sessions —
        #: see :class:`ChatShuttingDown`. Never cleared: a manager whose
        #: drain has run is finished, and the process is on its way down.
        self._shutting_down = False
        self._durable = DurableTurns(self)
        # Per-user message-rate window (chat-msgs:...) and daily token spend
        # (chat-tokens:...) now live in the coordination backend (see
        # _msg_window_key / _daily_token_keys below) instead of process-local
        # structures — a process-local deque/dict would give each replica of
        # a multi-process deployment its own independent quota, letting a
        # client multiply its effective limit by the replica count.
        #
        # Spawn-time authoring profile per session id (not persisted). Set in
        # create_session, consumed in _spawn_live. After a process restart the
        # map is empty, but the profile is already materialized on disk in the
        # session workdir, so resume still resolves the persona + skill.
        self._session_profiles: dict[str, str] = {}
        #: Draft skills being PREVIEWED, keyed by session id. Same shape and
        #: lifetime as `_session_profiles`: set at create, read once at spawn,
        #: dropped with the session. In memory only and never persisted — the
        #: draft belongs to the author's browser, and a preview that outlived
        #: the tab would be a copy of unfinished work nobody asked us to keep.
        self._session_preview_skills: dict[str, dict] = {}
        #: Rendered per-session context for a profiled session, appended to
        #: the profile's CLAUDE.md at spawn. Same lifetime as
        #: `_session_profiles`: set at create, read once at spawn, dropped on
        #: kill. Text only — the API layer rendered it under the caller's
        #: identity (app/chat/profile_context.py), so nothing here has to
        #: know what it says or whose agent it names.
        self._session_profile_contexts: dict[str, str] = {}
        #: When this process last STARTED a speculative pre-warm per chat id
        #: (monotonic seconds), and which ones are still running. The trigger
        #: is the composer getting focus — something a user produces many
        #: times a minute by clicking in and out — so the dedupe is what keeps
        #: "pre-warm on focus" from becoming "spawn a container per click".
        #: In memory only: a pre-warm is a performance bet on one process's
        #: live session, and a replica that has not placed it simply places
        #: its own.
        self._prewarm_started_at: dict[str, float] = {}
        self._prewarm_inflight: set[str] = set()
        self._prewarm_tasks: set[asyncio.Task] = set()
        self._background_tasks: set[asyncio.Task] = set()
        self._ticket_renewal_slots = asyncio.Semaphore(2)
        self._prewarm_fast_ids: set[str] = set()
        self._audit_writes: set[asyncio.Task] = set()
        self._runner_installs: set[asyncio.Task] = set()
        self._workspace_preparations = WorkspacePreparation()
        self._pending_dispatch_tasks: dict[str, asyncio.Task] = {}
        self._pending_dispatch_poll: asyncio.Task | None = None
        self._pending_dispatch_wake = asyncio.Event()
        self._pending_scan_backlog: deque[str] = deque()
        self._pending_scan_cursor: tuple[datetime, str, int] | None = None
        self._pending_scan_before: datetime | None = None
        self._known_protocol_sessions: set[str] = set()
        self._engine_retire_failures: dict[str, int] = {}
        self._engine_tool_fingerprint: dict[str, str | None] = {}
        self._revocation_checked: dict[str, float] = {}
        # Per-chat_id session lock (Critical-1 fix, wave-2F task 5
        # hardening) — one per chat_id, created on first use. Guards
        # attach()'s ENTIRE ACTIVE/PAUSED/takeover/resume-from-row/spawn
        # decision tree, held from the very first `self._live.get` read
        # through to the point a LiveSession with a real handle is
        # registered (spawn/resume/takeover all complete before release).
        # send_user_message()'s "no local live session yet" resume-from-row/
        # spawn decision takes the SAME lock (re-checking `self._live` after
        # acquiring it) — see that method's docstring for the double-spawn
        # window this closes between it and a concurrent attach().
        #
        # This replaces a narrower predecessor (`_takeover_locks`) that only
        # ever guarded `_takeover_foreign_session` — that split was exactly
        # the gap: `_takeover_foreign_session` registered a state=NEW
        # LiveSession (no handle yet) into `self._live` and released its own
        # lock's *decision* section before `_respawn_fresh` finished
        # spawning, so a SECOND attach() for the same chat_id on the same
        # gateway landing in that window would find `self._live.get(chat_id)`
        # already non-None, skip the ACTIVE/PAUSED branches (state is NEW),
        # skip the takeover branch (owner_of now resolves to THIS gateway,
        # since the first caller's claim already landed), see no sandbox_id
        # on the repo row (already cleared before the fresh spawn), and fall
        # through to `_spawn_live` — a second, entirely independent spawn
        # that clobbers `self._live[chat_id]` and leaks the first spawn's
        # task/sandbox. Wrapping attach()'s whole body in ONE lock per
        # chat_id closes that: a second attach() call for the same chat_id
        # now simply blocks until the first one has fully finished (spawn,
        # resume, or takeover included) before it ever reads `self._live`,
        # so it always observes a settled ACTIVE/PAUSED state (or a clean
        # SessionNotFound) — never a mid-flight NEW stub. See
        # `_get_session_lock` and `attach()`'s docstring for the full
        # mechanism. Left effectively uncontended under the default
        # `memory` coordination backend / single-gateway deployments (no
        # concurrent attach() for the same chat_id in practice there), same
        # as its predecessor.
        #
        # Bounded registry (Devin review follow-up, wave-2F task 8): a
        # naive "never removed" map grows by one entry for every chat_id
        # ever attached, for the process's entire lifetime — an unbounded
        # leak on a long-lived gateway with high session churn. Evicting
        # eagerly inside `kill()` was considered and rejected: `kill()`
        # does NOT take this lock at all (it mutates `self._live` directly),
        # so an eviction there can only use `not lock.locked()` as its
        # signal. That signal has a real gap — `asyncio.Lock.release()`
        # sets `_locked = False` and *schedules* (via `call_soon`, not
        # synchronously) the next waiter's resumption; in the window
        # between that `release()` and the waiter actually resuming and
        # re-setting `_locked = True`, `.locked()` reports `False` even
        # though a waiter is about to take ownership. `asyncio.Lock`
        # exposes no public "has pending waiters" query, so there is no
        # race-free way to tell "genuinely idle" apart from "just released,
        # a waiter is about to claim it" from outside the lock itself. If
        # an eviction lands in that window, a queued waiter and a brand
        # new `_get_session_lock(chat_id)` caller end up holding two
        # different `Lock` objects for the same `chat_id` — exactly the
        # double-spawn class this lock exists to prevent, just relocated a
        # layer up. Rather than relying on a private `_waiters` attribute
        # to close that gap (undocumented CPython internals, not part of
        # the public asyncio API), this is bounded instead: an
        # `OrderedDict` (`_get_session_lock` moves a key to the end on
        # every access — LRU order) evicts its *oldest, currently-unlocked*
        # entries once the map exceeds `_SESSION_LOCKS_MAX_ENTRIES`. Any
        # entry that is `.locked()` at eviction time is left in place and
        # retried on a later call, so contended locks are never touched.
        # This still shares the same theoretical release/resume window
        # above, but only when the map is already at the cap — i.e. it
        # trades "eviction never happens" for "eviction (and its narrow
        # residual race) only becomes possible once tens of thousands of
        # distinct sessions have ever been attached on this process,"
        # which bounds worst-case memory instead of chasing full
        # eviction-time safety with no clean way to prove it.
        self._session_locks: OrderedDict[str, asyncio.Lock] = OrderedDict()
        self._reclaim_lock = asyncio.Lock()
        # TEAG-214 Devin finding ("Concurrent resumes exceed conversation
        # cap"): _enforce_concurrency_cap_on_resume's own check-then-act was
        # racy across two DIFFERENT chat_ids of the same user — a per-chat_id
        # lock (_session_locks above) does not serialize them. This is a
        # per-USER lock, taken only for the brief, synchronous check-and-
        # reserve step (see _get_cap_lock), plus the reservation set it
        # protects: a chat_id lands here the moment its resume is granted a
        # slot, and is removed (see _release_resume_reservation) once the
        # turn actually started (session_counts_toward_cap then sees it via
        # turn_in_flight instead) or the resume failed before that. Without
        # it, two concurrent resumes could both observe the same "one slot
        # free" snapshot and both proceed.
        self._cap_locks: OrderedDict[str, asyncio.Lock] = OrderedDict()
        self._resuming_chat_ids: set[str] = set()
        # #1973: (chat_id, client_msg_id) pairs already ACCEPTED (persisted)
        # by send_user_message, oldest-first, trimmed at
        # `_ACCEPTED_MSG_IDS_MAX_ENTRIES`. An entry is written only after the
        # `chat_messages` row exists, which is what lets the WS route keep
        # retrying a send that raised while the sandbox was still booting
        # while still making a genuine re-delivery of the same submit a no-op.
        # Process-local by design — see send_user_message's docstring.
        self._accepted_msg_ids: OrderedDict[tuple[str, str], None] = OrderedDict()
        # Track C7 (@delegation MVP): chat_id -> delegation_depth for the
        # sessions this process created on a backend that does not persist
        # `chat_sessions.delegation_depth` (the frozen DuckDB app-state
        # backend, A3). The durable column is the source of truth; this is
        # only its in-process stand-in there, so a session this process did
        # not create has an UNKNOWN depth, which `_delegation_depth_of`
        # resolves fail-closed for an agent-API session. Only an entry the
        # fallback would get wrong is kept (an agent-API session at depth 0),
        # one small entry each for the process's lifetime; DuckDB app-state
        # is single-process.
        self._unpersisted_delegation_depth: dict[str, int] = {}
        # #2268: in-flight turn-end artifact harvest per chat_id. One at a
        # time per session (a turn ending while the previous harvest still
        # runs is skipped, not queued — see _schedule_artifact_harvest), and
        # the entry is dropped by the task's own done-callback, so this never
        # grows past the number of sessions harvesting right now.
        self._harvest_tasks: dict[str, asyncio.Task] = {}
        self._push = ChatPushNotifier()
        self._card_inbox = ChatCardInbox()
        self._card_facts = ChatCardFacts()
        self._card_answers = CardAnswers()
        self._harvest_rerun_turn_ids: dict[str, str | None] = {}
        # Sessions whose turn ended while their previous harvest was still
        # running: one more harvest is due once that one finishes (a set, so
        # any number of deferrals collapse into a single re-run).
        self._harvest_rerun: set[str] = set()
        # Sessions being torn down: no further turn-end harvest may be
        # scheduled for them (`quiesce_harvests`). Without this a `done`
        # frame arriving between the delete's own harvest and `kill()` could
        # start a background harvest that then reads a sandbox being
        # destroyed under it (Devin review round 6 on #2489).
        self._harvest_closed: set[str] = set()
        # PR #2487 review: per-session mutex shared by EVERY
        # `harvest_session_now` caller — the turn-end hook and the
        # `DELETE /api/v1/sessions/{id}` route alike. `_harvest_tasks` above
        # only serializes the turn-end path against itself; a delete racing
        # an in-flight turn-end harvest used to let both list `outputs/`
        # before either wrote its rows and insert a duplicate
        # `agent_artifacts` row per file. Entries are refcounted and dropped
        # by their last caller, so this never grows past the number of
        # sessions harvesting right now.
        self._harvest_gates: dict[str, _HarvestGate] = {}
        self._agent_job_turns = agent_job_turns.BoundTurns()
        self._cancel_evidence_tasks: set[asyncio.Task] = set()
        self._fast_path_tasks: set[asyncio.Task] = set()
        self._run_dispatch: dict[tuple[str, str], tuple[str, str | None]] = {}

    @staticmethod
    def _daily_spend_key(user_email: str) -> str:
        date_bucket = datetime.now(UTC).strftime("%Y%m%d")
        return f"chat-spend:{user_email}:{date_bucket}:musd"

    @staticmethod
    def _record_daily_spend(user_email: str, spend_usd: float | None) -> None:
        micro = _to_micro_usd(spend_usd or 0.0)
        if micro <= 0:
            return
        try:
            coordination().incr(ChatManager._daily_spend_key(user_email), amount=micro, ttl_s=_DAILY_SPEND_TTL_SEC)
        except CoordinationUnavailable:
            logger.warning(
                "daily spend cap: coordination backend unavailable; turn's spend not recorded for %s",
                user_email,
            )

    def _record_turn_usage(self, live: LiveSession, frame: dict) -> None:
        """Record one completed assistant turn in ``usage_turns``.

        This is the only place a chat turn's PROMPT-CACHE figures are kept.
        ``chat_messages`` cannot grow columns for them (the DuckDB app-state
        ladder is frozen under A3), and a chat's session jsonl is exported
        only when the session ends — so before this write a live chat's
        cached-context volume, the dominant term in a long session's cost,
        was simply unmeasured. Writing here also covers every surface at
        once: web, Slack, Telegram and the agent runtime all funnel their
        turns through this one frame-persist seam.

        Never raises and never blocks the turn on telemetry:

        * ``usage_turns`` is Postgres-only by construction (A3), so on a
          DuckDB app-state instance there is nothing to write to — that is a
          supported configuration, and it stays silent rather than warning on
          every single turn;
        * any other failure is logged at WARNING and swallowed. The user's
          answer is already persisted at this point; losing a measurement
          must never cost them the turn.
        """
        token_fields = ("tokens_in", "tokens_out", "cache_read_tokens", "cache_creation_tokens")
        if all(frame.get(field_name) is None for field_name in token_fields):
            # Some producers (the engine provider) emit an assistant message
            # with no usage on it at all. Storing zeros would assert a
            # measurement nobody made — and would drag every average down.
            return
        try:
            if not use_pg():
                return
            user_id: str | None = None
            with contextlib.suppress(Exception):
                # Identity is best-effort: a turn from an address with no
                # `users` row is still worth measuring, just unattributed.
                user_id = (users_repo().get_by_email(live.user_email) or {}).get("id")
            usage_turns_repo().insert_batch(
                [
                    {
                        # Same key the session export writes its jsonl under
                        # (``chat-<chat_id>.jsonl``), so a chat's live turns
                        # and its later session summary describe one session.
                        "session_file": f"chat-{live.chat_id}.jsonl",
                        "session_id": str(live.chat_id),
                        "user_id": user_id,
                        # The value `chat_sessions.surface` holds — web /
                        # slack_dm / slack_thread / telegram / api.
                        "surface": live.surface,
                        # The turn's own id (spec 3.2) — the same value the
                        # trace, the frames and the call ledger use, so the
                        # token table can be joined to them. One id per turn,
                        # written exactly once, so it is still the unique key
                        # it has always been; the fallback covers a frame
                        # arriving with no delivered turn behind it (a
                        # post-restart replay). The EXECUTING turn's id, like the
                        # assistant row: with a message queued behind this
                        # turn, the last delivered id belongs to that one.
                        "turn_uuid": _executing_turn_id(live) or str(uuid4()),
                        "model": frame.get("model"),
                        "input_tokens": int(frame.get("tokens_in") or 0),
                        "output_tokens": int(frame.get("tokens_out") or 0),
                        "cache_read_tokens": int(frame.get("cache_read_tokens") or 0),
                        "cache_creation_tokens": int(frame.get("cache_creation_tokens") or 0),
                        "occurred_at": datetime.now(UTC),
                    }
                ]
            )
        except RequiresPostgresBackend:
            # The use_pg() guard above normally keeps us out of here; a
            # backend declared mid-process can still land on it. Expected
            # configuration, not a fault — stay quiet.
            return
        except Exception:
            logger.warning(
                "usage_turns write failed for chat turn in %s (non-fatal)",
                live.chat_id,
                exc_info=True,
            )

    def _hydrate_frame_usage(self, live: LiveSession, frame: dict) -> None:
        """Fill a usage-less assistant frame from the broker-observed turn
        counters (``app/chat/turn_usage.py``).

        The engine provider emits frames with no usage at all, while every
        LLM call of the turn transited the broker, which accumulated the
        provider-reported usage per session. Draining ALWAYS (destructively)
        and hydrating only a frame with no usage of its own gives two
        properties at once: a frame that carries numbers wins (the native
        provider's self-report), and the discarded drain is the double-count
        guard — native-sandbox calls ride the same broker route, so their
        counters accumulate too and must not leak into a later turn.

        Runs BEFORE ``append_message``, so one hydration point feeds every
        existing consumer unchanged: the persisted ``chat_messages`` tokens
        (what ``max_session_tokens`` sums), the daily spend counters, and
        the ``usage_turns`` row. ``drain_turn_usage`` never raises; a
        coordination outage leaves the frame untouched and the turn records
        exactly as before this feature existed.

        Completion TIMING (``drain_turn_timing``) is hydrated on its own
        rule: no frame producer reports it — only the broker, which forwards
        every completion, can measure a completion's wall time — so it is
        stamped whenever the counters hold any, even on a frame that carries
        its own tokens. No double count is possible: nothing else ever
        writes it.
        """
        from src.routed_usage import routed_turn_usage

        frame.pop("cost_usd", None)
        frame.pop("cost_complete", None)
        current_turn_id = _executing_turn_id(live)
        is_routed_turn = current_turn_id in live.copilot_routed_turns
        routed = None
        try:
            if is_routed_turn:
                routed = routed_turn_usage(live.chat_id, current_turn_id or "")
        except Exception:
            logger.warning("Routed usage unavailable for %s", live.chat_id, exc_info=True)
            if is_routed_turn:
                frame.update(model="routed", cost_usd=None, cost_complete=False)
        timing = drain_turn_timing(live.chat_id, turn_id=current_turn_id)
        if current_turn_id is not None and not is_routed_turn:
            legacy_timing = drain_turn_timing(live.chat_id)
            if timing is None:
                timing = legacy_timing
        if timing is not None and frame.get("llm_calls") is None:
            frame["llm_calls"] = timing["llm_calls"]
            frame["llm_duration_ms"] = timing["llm_duration_ms"]
            frame["llm_ttfb_ms"] = timing["llm_ttfb_ms"]
        drained = drain_turn_usage(live.chat_id, turn_id=current_turn_id)
        if current_turn_id is not None and not is_routed_turn:
            legacy_usage = drain_turn_usage(live.chat_id)
            if drained is None:
                drained = legacy_usage
        if routed is not None:
            usage = routed["usage"]
            for frame_key, usage_key in (
                ("tokens_in", "input_tokens"),
                ("tokens_out", "output_tokens"),
                ("cache_read_tokens", "cache_read_tokens"),
                ("cache_creation_tokens", "cache_creation_tokens"),
            ):
                ledger_value = int(usage[usage_key] or 0)
                frame[frame_key] = (
                    ledger_value
                    if routed["cost_complete"]
                    else max(int(frame.get(frame_key) or 0), int((drained or {}).get(usage_key) or 0), ledger_value)
                )
            frame.update(model=routed["model"], cost_usd=routed["cost_usd"], cost_complete=routed["cost_complete"])
            timings = [
                frame,
                timing or {},
                {
                    "llm_calls": usage["llm_timed_calls"],
                    "llm_duration_ms": usage["llm_duration_ms"],
                    "llm_ttfb_ms": None,
                },
            ]
            measured = [
                candidate
                for candidate in timings
                if int(candidate.get("llm_calls") or 0) > 0 and candidate.get("llm_duration_ms") is not None
            ]
            if measured:
                selected = max(measured, key=lambda candidate: int(candidate["llm_calls"]))
                for field_name in ("llm_calls", "llm_duration_ms", "llm_ttfb_ms"):
                    frame[field_name] = selected.get(field_name)
            return
        if drained is None:
            return
        token_fields = ("tokens_in", "tokens_out", "cache_read_tokens", "cache_creation_tokens")
        if any(frame.get(field_name) is not None for field_name in token_fields):
            return  # the frame's own usage wins; drained counters are discarded
        frame["tokens_in"] = drained["input_tokens"]
        frame["tokens_out"] = drained["output_tokens"]
        frame["cache_read_tokens"] = drained["cache_read_tokens"]
        frame["cache_creation_tokens"] = drained["cache_creation_tokens"]
        if not frame.get("model") and drained.get("model"):
            frame["model"] = drained["model"]

    # --- turn structure for tracing (spec 3.2) ---------------------------
    #
    # A turn is a span: opened where the user message is delivered, closed
    # where the answer lands, with one child span per tool call and the
    # broker's completion spans parented under it from whatever replica
    # forwarded them (``app/chat/turn_context.py``). Every call below is
    # wrapped: the pump drains the runner's stdout, so an exception raised
    # here would cost the session its answer — a measurement is never worth
    # that.

    @staticmethod
    def _turn_actor_email(live: LiveSession, sender_email: str | None) -> str | None:
        """Who actually typed this turn, or ``None`` when that is unknowable.

        ``live.user_email`` is the session's OWNER, and the only possible
        sender when the delivery carries no attribution, so naming them is
        exact, not a guess.
        """
        if sender_email:
            return sender_email
        return live.user_email

    def _open_turn(
        self,
        live: LiveSession,
        *,
        message_id: str | None,
        prompt: str = "",
        sender_email: str | None = None,
    ) -> None:
        """Open the turn span, publish the turn record, and open this turn's
        ``agent_runs`` row. Never raises.

        The two identity lookups are resolved BEFORE the tracing block
        rather than inside it, because the run record needs the same pair —
        and because a tracer that raises must not be able to take the run
        record down with it. A chat turn that leaves no run is the defect
        this method exists to have fixed (#2594); it would be a poor fix
        that an OTLP hiccup could undo.
        """
        self._start_turn_latency_clock(live)
        live.turn_sender_email = sender_email
        user_id = None
        with contextlib.suppress(Exception):
            # Best-effort, like every other identity read on this path:
            # a turn from an address with no `users` row is still worth
            # tracing, just unattributed.
            user_id = (users_repo().get_by_email(live.user_email) or {}).get("id")
        agent_id = None
        with contextlib.suppress(Exception):
            agent_id = getattr(self._repo.get_session(live.chat_id), "agent_id", None)
        try:
            surface = str(getattr(live.surface, "value", live.surface) or "")
            workload, purpose = turn_labels(surface, live.user_email)
            live.turn_span = _otel.start_turn_span(
                session_id=live.chat_id,
                turn_id=live.turn_id,
                user_id=user_id,
                agent_id=agent_id,
                surface=surface,
                workload=workload,
            )
            trace_id, span_id = _otel.span_ids(live.turn_span)
            publish_turn(
                live.chat_id,
                TurnRecord(
                    turn_id=str(live.turn_id),
                    trace_id=trace_id,
                    span_id=span_id,
                    started_at=datetime.now(UTC).isoformat(),
                    user_id=user_id,
                    agent_id=agent_id,
                    surface=surface,
                    workload=workload,
                    message_id=message_id,
                    purpose=purpose,
                ),
            )
        except Exception:
            logger.debug("turn open failed for %s (non-fatal)", live.chat_id, exc_info=True)
        turn_record.on_open(live)
        # Who the RUN is attributed to is a different question from the one
        # the span answers. The span and ``usage_turns`` attribute a turn's
        # COST to the session owner (who pays for it, and an assistant
        # message has no sender of its own to bill); ``agent_runs`` records
        # who CAUSED the run — the distinction
        # ``migrations/versions/0121_agent_runs.py`` draws between
        # ``owner_user_id`` and ``triggered_by_user_id``. Here it decides
        # more than attribution, so it is resolved separately rather than
        # reusing the span's id (see ``_turn_actor_email``).
        actor_email = self._turn_actor_email(live, sender_email)
        actor_user_id: str | None = None
        if actor_email and actor_email == live.user_email:
            actor_user_id = user_id  # already resolved above; no second lookup
        elif actor_email:
            with contextlib.suppress(Exception):
                actor_user_id = (users_repo().get_by_email(actor_email) or {}).get("id")
        self._open_agent_run(live, agent_id=agent_id, user_id=actor_user_id, prompt=prompt)

    @staticmethod
    def _start_turn_latency_clock(live: LiveSession) -> None:
        live.turn_opened_at = time.perf_counter()
        live.turn_is_first = live.turns_opened == 0
        live.turns_opened += 1
        live.turn_first_token_observed = False
        live.turn_first_token_ms = None
        live.turn_model_start_seconds = None

    def _observe_turn_start_latency(self, live: LiveSession, frame: dict, arrived: float) -> None:
        if live.turn_opened_at is None:
            return
        ftype = frame.get("type")
        is_token = ftype == "token" and not live.turn_first_token_observed
        is_thinking = ftype == "activity" and frame.get("kind") == "thinking" and live.turn_model_start_seconds is None
        if not (is_token or is_thinking):
            return
        elapsed = max(0.0, arrived - live.turn_opened_at)
        engine = "kai" if self._is_kai_session(live) is True else "runner"
        surface = str(getattr(live.surface, "value", live.surface) or "")
        turn = "first" if live.turn_is_first else "subsequent"
        if is_thinking:
            live.turn_model_start_seconds = elapsed
            _metrics.record_chat_model_start(engine, surface, turn, elapsed)
            return
        live.turn_first_token_observed = True
        live.turn_first_token_ms = int(elapsed * 1000)
        _metrics.record_chat_first_token(engine, surface, turn, elapsed)
        logger.info(
            "chat turn start latency",
            extra={
                "event": "chat_turn_start_latency",
                "session_id": live.chat_id,
                "turn_id": _executing_turn_id(live),
                "engine": engine,
                "surface": surface,
                "turn": turn,
                "first_token_seconds": round(elapsed, 3),
                "model_start_seconds": (
                    None if live.turn_model_start_seconds is None else round(live.turn_model_start_seconds, 3)
                ),
            },
        )

    def _open_agent_run(
        self,
        live: LiveSession,
        *,
        agent_id: str | None,
        user_id: str | None,
        prompt: str,
    ) -> None:
        """Record that this chat turn is a run of ``agent_id`` (#2594).

        A no-op for a session with no agent and for the ``api`` surface,
        which is the ``POST /responses`` / delegation path — that one opens
        its own row at dispatch (``app/api/agent_runtime.py``), and a second
        one here would file every API run twice.

        ``user_id`` is the SESSION OWNER's, resolved once by ``_open_turn``
        for the turn span — so the turn is attributed to the owner. Same
        attribution the span and the ``usage_turns`` row already use, and
        the same reason: an assistant turn has no sender of its own, and
        one definition across the three is worth more than a better one in
        only this place.

        Never raises and never blocks the turn: ``open_chat_run`` swallows
        its own failures and answers ``None``, which simply means this turn
        leaves no run — the same (degraded, not wrong) behaviour every chat
        turn had before this existed.
        """
        if (
            not agent_id
            or getattr(live, "channel_seat", False)
            or str(getattr(live.surface, "value", live.surface) or "") == Surface.API.value
        ):
            return
        live.turn_run = open_chat_run(
            agent_id=str(agent_id),
            session_id=live.chat_id,
            prompt=prompt,
            triggered_by_user_id=user_id,
            turn_id=str(live.turn_id) if live.turn_id else None,
        )
        if live.turn_run is not None and live.turn_id:
            if len(live.run_bindings) >= _RUN_BINDINGS_MAX:
                live.run_bindings.pop(next(iter(live.run_bindings)))
            live.run_bindings[live.turn_id] = live.turn_run.run_id

    @staticmethod
    def _tool_key(frame: dict, live: LiveSession) -> str:
        """Pairing key for a tool call and its result. The engine's
        ``tool_use_id`` when it sent one; otherwise the call's ordinal in the
        turn, which pairs correctly for the sequential case and is at worst a
        mis-paired span for a provider that both omits ids and interleaves."""
        tool_use_id = frame.get("tool_use_id")
        return str(tool_use_id) if tool_use_id else f"#{live.turn_tool_calls}"

    def _open_tool_span(self, live: LiveSession, frame: dict) -> None:
        try:
            live.turn_tool_calls += 1
            live.turn_tool_spans[self._tool_key(frame, live)] = _otel.start_tool_span(
                tool=str(frame.get("tool")),
                # The same digest the `chat.tool_call` audit record carries —
                # the arguments themselves never leave the instance.
                args_hash=_private_safe_args_hash(frame),
                parent=live.turn_span,
            )
        except Exception:
            logger.debug("tool span open failed for %s (non-fatal)", live.chat_id, exc_info=True)

    def _close_tool_span(self, live: LiveSession, frame: dict) -> None:
        try:
            span = live.turn_tool_spans.pop(self._tool_key(frame, live), None)
            if span is not None:
                _otel.end_tool_span(span, is_error=bool(frame.get("is_error")))
        except Exception:
            logger.debug("tool span close failed for %s (non-fatal)", live.chat_id, exc_info=True)

    def _close_turn(
        self, live: LiveSession, frame: dict, *, turn_id: str | None = None, reason: str | None = None
    ) -> None:
        """End the turn span with what the turn cost, and close the
        ``agent_runs`` row this turn opened. Idempotent (both handles are
        taken off the session first, so a ``done`` following an
        ``assistant_message`` closes nothing twice) and never raises.

        ``reason`` names why a turn is being ended from OUTSIDE its own
        frame stream — the session parked, the sandbox died for good,
        another gateway took over. Those callers synthesize a ``done``
        frame, which on its own is indistinguishable from a turn that simply
        produced nothing, so the run would otherwise record every one of
        them as ``no_answer``. It reaches the RUN only
        (``app.chat.agent_run_chat.CLOSE_REASONS``); the span's status stays
        whatever ``turn_error_kind`` made it, because none of these is an
        error the turn itself reported.
        """
        turn_id = turn_id if turn_id is not None else _executing_turn_id(live)
        if frame.get("type") == "done":
            live.completed_turn_seen = True
        self._end_standing_capture(live.chat_id, turn_id)
        # Taken off the session BEFORE the span bookkeeping, which returns
        # early when there is no span to end: a run whose span never opened
        # (a tracer that raised) still has to be closed. Nothing else will
        # ever write that row — no job, no worker, no later request knows it
        # exists — so it would sit `running` forever, a phantom in-flight
        # turn on every surface that reads runs.
        if reason is not None and frame.get("type") == "done":
            frame["completion"] = COMPLETION_UNVERIFIED
        run, live.turn_run = live.turn_run, None
        usage: dict | None = None
        cost: float | None = None
        try:
            # Not spelled as the `assistant_message` persist branch below:
            # tests/test_chat_sources_verdict.py locates that branch by its
            # first occurrence in this file.
            is_assistant = frame.get("type") == "assistant_message"
            if is_assistant or "cost_complete" in frame:
                usage = {
                    "model": frame.get("model"),
                    "input_tokens": int(frame.get("tokens_in") or 0),
                    "output_tokens": int(frame.get("tokens_out") or 0),
                    "cache_read_tokens": int(frame.get("cache_read_tokens") or 0),
                    "cache_creation_tokens": int(frame.get("cache_creation_tokens") or 0),
                }
                cost = (
                    frame.get("cost_usd")
                    if "cost_complete" in frame
                    else round(
                        aggregate_cost_usd(
                            model=frame.get("model"),
                            input_tokens=usage["input_tokens"],
                            output_tokens=usage["output_tokens"],
                            cache_read_tokens=usage["cache_read_tokens"],
                            cache_creation_tokens=usage["cache_creation_tokens"],
                        ),
                        6,
                    )
                )
        except Exception:
            logger.debug("turn cost derivation failed for %s (non-fatal)", live.chat_id, exc_info=True)
        try:
            span, live.turn_span = live.turn_span, None
            if span is not None:
                # A tool still open at turn end (the turn was cancelled, or
                # the provider never sent the result) would otherwise never
                # be exported at all — an unended span is invisible.
                for tool_span in live.turn_tool_spans.values():
                    _otel.end_tool_span(tool_span, is_error=False)
                live.turn_tool_spans = {}
                _otel.end_turn_span(
                    span,
                    tool_calls=live.turn_tool_calls,
                    usage=usage,
                    cost_usd=cost,
                    error_kind=live.turn_error_kind,
                )
                self._mark_turn_closed(live, turn_id)
        except Exception:
            logger.debug("turn close failed for %s (non-fatal)", live.chat_id, exc_info=True)
        self._close_agent_run(live, run, frame, usage, cost, reason=reason)
        if turn_id:
            live.copilot_routed_turns.discard(turn_id)

    @staticmethod
    def _end_standing_capture(chat_id: str, turn_id: str | None) -> None:
        try:
            from src.standing_instructions import settings as standing_settings

            if turn_id and standing_settings.enabled():
                standing_capture.end_context(chat_id, turn_id)
        except Exception:
            logger.debug("standing instruction capture context not ended for %s", chat_id, exc_info=True)

    def _close_agent_run(
        self,
        live: LiveSession,
        run: ChatRun | None,
        frame: dict,
        usage: dict | None,
        cost: float | None,
        *,
        reason: str | None = None,
    ) -> None:
        """Close this turn's ``agent_runs`` row with how the turn went.

        A no-op when the turn opened no run. The status is derived from the
        same two fields the turn span's own status is
        (``turn_error_kind`` / ``last_turn_outcome``, see
        ``app.chat.agent_run_chat.chat_run_outcome``), so a run and its trace
        can never disagree about one turn — and the usage and cost handed in
        are the SAME figures the span and the ``usage_turns`` row carry,
        derived once above rather than measured a second time here.
        """
        if run is None:
            return
        status, error_code, error_message = chat_run_outcome(
            frame,
            error_kind=live.turn_error_kind,
            turn_outcome=live.last_turn_outcome,
            reason=reason,
        )
        close_chat_run(
            run,
            status=status,
            # Only a turn that produced an answer has one to summarize; a
            # failed turn must not have a "what I did" invented for it.
            summary=summarize_answer(frame.get("content"))
            if status == "succeeded" and not session_audience.is_private(live.chat_id)
            else None,
            error_code=error_code,
            error_message=error_message,
            usage=usage,
            cost_usd=cost,
        )

    def _mark_turn_closed(self, live: LiveSession, turn_id: str | None) -> None:
        """Re-publish the turn record with ``ended_at`` set (same key, same
        TTL, every other field unchanged) so a reader outside this turn —
        memory provenance is the one that matters (finding B) — can tell the
        turn is over instead of assuming it is still live. Never deletes the
        record: the broker's late-completion linkage (finding A) still needs
        a closed turn's ids for a completion that lands after this point.

        Best-effort and non-fatal, like every other step in ``_close_turn``:
        a read/publish failure just leaves the record looking open, which is
        the same degraded (not wrong) behavior this feature did not exist
        without.
        """
        record = read_turn(live.chat_id)
        if record is None or record.turn_id != str(turn_id):
            return  # already overwritten by a newer turn; nothing to close
        publish_turn(live.chat_id, replace(record, ended_at=datetime.now(UTC).isoformat()))

    def _capture_bound_turn(
        self, live: LiveSession, turn_id: str | None, kind: str, **fields: Any
    ) -> agent_job_turns.TurnEnvelope | None:
        bound = self._agent_job_turns.get(live.chat_id, turn_id)
        if bound is None:
            return None
        return self._agent_job_turns.capture(
            agent_job_turns.TurnEnvelope(
                chat_id=bound.chat_id,
                turn_id=bound.turn_id,
                job_id=bound.job_id,
                generation=bound.generation,
                kind=kind,
                unattended_denials=live.turn_unattended_denials or None,
                unattended_denied_tool=live.turn_unattended_denied_tool,
                **fields,
            )
        )

    def _attach_record_sources(self, live: Any, sources: dict[str, Any]) -> None:
        from src.corporate_memory.usage import CHAT_SOURCE, record_cited

        try:
            found = users_repo().get_by_email(live.user_email)
            owner = dict(found) if found else None
            session_row = self._repo.get_session(live.chat_id) if owner else None
            reader = content_principal(session_row, owner) if owner and session_row is not None else None
        except Exception:
            logger.warning("record sources: no reader for session %s — claims dropped", live.chat_id, exc_info=True)
            owner = reader = None
        cited = attach_record_sources(sources, reader, live.chat_id)
        if cited and owner:
            record_cited(str(live.chat_id), cited, user_id=owner.get("id"), source=CHAT_SOURCE)
        decisions = [claim["ref"] for claim in sources.get("claims") or [] if claim.get("kind") == "decision"]
        if decisions and owner:
            from src.company_decisions.usage import record_retrieved
            from src.repositories.company_decision_usage_pg import SOURCE_CHAT

            record_retrieved(decisions, user_id=owner.get("id"), source=SOURCE_CHAT, thread_id=str(live.chat_id))

    def _done_completion(self, frame: dict, live: LiveSession | None = None) -> str:
        if getattr(self._runtime_for_session(live).provider, "done_provenance", False) is not True:
            return COMPLETION_UNVERIFIED
        value = frame.get("completion") or getattr(
            self._runtime_for_session(live).provider, "done_completion_default", None
        )
        return value if value in COMPLETIONS else COMPLETION_UNVERIFIED

    def _record_turn_completion(
        self, live: LiveSession, turn_id: str | None, completion: str | None, answered_turn: bool
    ) -> None:
        if not turn_id:
            return
        self._agent_job_turns.stamp_completion(live.chat_id, turn_id, completion)
        run_id = live.run_for_turn.pop(turn_id, None)
        if run_id is None or not answered_turn or not completion_verified(completion):
            return
        self._run_dispatch.pop((live.chat_id, turn_id), None)
        task = asyncio.create_task(asyncio.to_thread(agent_run_cancel.confirm_cancel, run_id))
        self._cancel_evidence_tasks.add(task)
        task.add_done_callback(self._cancel_evidence_tasks.discard)

    def _schedule_fast_path(self, live: LiveSession) -> None:
        from app.worker.kinds_brain_fast_path import CHAT, enqueue_fast_path

        task = asyncio.create_task(asyncio.to_thread(enqueue_fast_path, CHAT, live.chat_id))
        self._fast_path_tasks.add(task)
        task.add_done_callback(self._fast_path_tasks.discard)

    def _follow_up_mergeable(self, live: LiveSession, turn_id: str | None) -> bool:
        if live.surface != Surface.WEB.value or not turn_id or turn_id in live.run_for_turn:
            return False
        from app.switches import switch_value

        try:
            return bool(switch_value("chat_merge_follow_ups"))
        except Exception:
            logger.warning("chat_merge_follow_ups could not be resolved; treating it as off", exc_info=True)
            return False

    def expect_run(self, chat_id: str, turn_id: str, run_id: str) -> None:
        live = self._live.get(chat_id)
        if live is not None and turn_id and run_id:
            live.run_for_turn[turn_id] = run_id

    async def _refuse_cancelled_delivery(self, live: LiveSession, turn_id: str | None) -> None:
        run_id = live.run_for_turn.get(turn_id) if turn_id else None
        try:
            if run_id is not None:
                cancelled = await asyncio.to_thread(agent_run_cancel.cancel_requested, run_id)
            elif turn_id and live.surface == Surface.API.value:
                run_id = await asyncio.to_thread(agent_run_cancel.cancelled_run_for_turn, live.chat_id, turn_id)
                cancelled = run_id is not None
            else:
                return
        except RequiresPostgresBackend:
            return
        except Exception:
            logger.warning(
                "session %s: the cancel check before delivery failed; delivering", live.chat_id, exc_info=True
            )
            return
        if cancelled:
            if turn_id:
                live.run_for_turn.pop(turn_id, None)
            raise RunDispatchRefused(BIND_CANCELLED, run_id)

    async def _terminate_sandbox_verified(self, sandbox_id: str | None) -> bool | None:
        if not sandbox_id:
            return None
        await self._destroy_sandbox(sandbox_id)
        return await self._verify_sandbox_terminated(sandbox_id)

    async def _destroy_sandbox(self, sandbox_id: str) -> bool:
        """Ask the provider to destroy ``sandbox_id``; True when the call
        itself succeeded. A failure is logged, never raised — whether it
        matters is the caller's call (a verifying provider answers through
        :meth:`_verify_sandbox_terminated`; an unverifiable one has only this
        bit to go on)."""
        try:
            await self._provider_for_reference(sandbox_id).destroy(sandbox_id=sandbox_id)
        except Exception:
            logger.warning("cancel teardown: destroying sandbox %s failed", sandbox_id, exc_info=True)
            return False
        return True

    async def _verify_sandbox_terminated(self, sandbox_id: str) -> bool | None:
        verify = getattr(self._provider_for_reference(sandbox_id), "verify_terminated", None)
        if verify is None:
            return None
        try:
            verified = await verify(sandbox_id=sandbox_id)
        except Exception:
            logger.warning("cancel teardown: verifying sandbox %s failed", sandbox_id, exc_info=True)
            return None
        return verified if isinstance(verified, bool) else None

    async def _terminate_within_deadline(
        self, sandbox_id: str | None, *, operation: Awaitable[bool | None] | None = None
    ) -> bool | None:
        try:
            return await asyncio.wait_for(
                operation if operation is not None else self._terminate_sandbox_verified(sandbox_id),
                timeout=agent_run_cancel.teardown_deadline_seconds(),
            )
        except TimeoutError:
            logger.warning("cancel teardown: terminating sandbox %s exceeded its deadline", sandbox_id)
            return None

    async def _cancelled_run_for_session(self, chat_id: str) -> str | None:
        try:
            return await asyncio.to_thread(agent_run_cancel.cancelled_run_for_session, chat_id)
        except RequiresPostgresBackend:
            return None
        except Exception:
            logger.warning(
                "session %s: the cancelled-run check before a respawn failed; not respawning", chat_id, exc_info=True
            )
            return CANCEL_LOOKUP_FAILED

    async def _refuse_cancelled_respawn(
        self, chat_id: str, *, sandbox_id: str | None, live: LiveSession | None = None
    ) -> str | None:
        run_id = await self._cancelled_run_for_session(chat_id)
        if run_id is None:
            return None
        current = await asyncio.to_thread(self._repo.get_session, chat_id)
        protected = _requires_verified_retirement(current)
        terminated: bool | None
        if protected and current is not None:
            terminated = (
                run_id != CANCEL_LOOKUP_FAILED
                and current.sandbox_id == sandbox_id
                and await self._retire_fixed_refs(current)
            )
        else:
            terminated = None if run_id == CANCEL_LOOKUP_FAILED else await self._terminate_sandbox_verified(sandbox_id)
        if terminated is True:
            await asyncio.to_thread(agent_run_cancel.confirm_cancels_for_session, chat_id)
            if not protected:
                await asyncio.to_thread(self._repo.clear_sandbox_ref, chat_id)
        if live is not None:
            live.state = SessionState.DEAD
            if self._live.get(chat_id) is live:
                self._live.pop(chat_id, None)
                self._drop_run_dispatch(chat_id)
            if live.turn_in_flight:
                self._close_turn(live, {"type": "done"}, reason="runner_gone")
                live.turn_in_flight = False
            cancel_task = asyncio.current_task()
            for task in [*live.tasks, live.inbound_task]:
                if task is not None and task is not cancel_task and not task.done():
                    task.cancel()
            self._publish_status(live, outcome="error", state="idle")
        await self._release_routing_lease(chat_id)
        logger.info("session %s: not resumed, its agent run %s was cancelled", chat_id, run_id)
        return run_id

    def _drop_run_dispatch(self, chat_id: str) -> None:
        for key in [k for k in self._run_dispatch if k[0] == chat_id]:
            del self._run_dispatch[key]
        self._card_answers.session_closed(chat_id)

    @contextlib.asynccontextmanager
    async def _proven_cancel_target(
        self, chat_id: str, turn_id: str | None, run_id: str | None
    ) -> AsyncIterator[tuple[str | None, str]]:
        if not (turn_id and run_id):
            yield None, "no_run_identity"
            return
        recorded = self._run_dispatch.get((chat_id, turn_id))
        if recorded is None or recorded[0] != run_id or not recorded[1]:
            yield None, "no_dispatch_identity"
            return
        session = await asyncio.to_thread(self._repo.get_session, chat_id)
        if getattr(session, "sandbox_id", None) != recorded[1]:
            yield None, "sandbox_replaced"
            return
        live = self._live.get(chat_id)
        if live is not None and live.handle is not None and getattr(live.handle, "sandbox_id", None) != recorded[1]:
            yield None, "sandbox_replaced"
            return
        acquiring = asyncio.ensure_future(
            asyncio.to_thread(agent_run_cancel.hold_unresolved_cancel, run_id, chat_id, turn_id)
        )
        try:
            claim = await asyncio.shield(acquiring)
        except asyncio.CancelledError:
            acquiring.add_done_callback(_release_late_claim)
            raise
        if claim is None:
            self._run_dispatch.pop((chat_id, turn_id), None)
            yield None, "cancel_resolved"
            return
        try:
            yield recorded[1], ""
        finally:
            await asyncio.to_thread(claim.release)

    async def cancel_teardown(self, chat_id: str, op_id: str = "", *, turn_id: str | None, run_id: str | None) -> bool:
        async with self._get_session_lock(chat_id):
            return await self._cancel_teardown_locked(chat_id, op_id, turn_id=turn_id, run_id=run_id)

    async def _cancel_teardown_locked(
        self, chat_id: str, op_id: str, *, turn_id: str | None, run_id: str | None
    ) -> bool:
        verified: bool | None = None
        reason = ""
        try:
            if getattr(self._runtime_for_session(chat_id).provider, "verifies_termination", False) is not True:
                reason = "provider_cannot_verify"
                if turn_id:
                    await self.cancel(chat_id, expected_turn_id=turn_id)
                return False
            live = self._live.get(chat_id)
            barrier = live._stdin_lock if live is not None else contextlib.nullcontext()
            async with barrier, self._proven_cancel_target(chat_id, turn_id, run_id) as (sandbox_id, reason):
                if sandbox_id is None:
                    return False
                if live is not None:
                    live.cancel_teardown_pending = True
                    live.state = SessionState.DEAD
                    current = asyncio.current_task()
                    for task in live.tasks:
                        if task is not current and not task.done():
                            task.cancel()
                    if live.handle is not None:
                        try:
                            await live.handle.kill()
                        except Exception:
                            logger.warning("cancel teardown: stopping the runner of %s failed", chat_id, exc_info=True)
                verified = await self._terminate_within_deadline(sandbox_id)
            if verified is not True:
                reason = "termination_not_verified"
                return False
            await asyncio.to_thread(agent_run_cancel.confirm_session_cancels, chat_id)
            self._run_dispatch.pop((chat_id, turn_id), None)
            if live is None:
                await asyncio.to_thread(self._repo.clear_sandbox_ref, chat_id)
                return True
            live.cancel_teardown_pending = False
            await self._kill_locked(chat_id, reason="agent_run_cancelled")
            return True
        except Exception as exc:
            logger.exception("cancel teardown failed for %s", chat_id)
            verified = None
            reason = f"{type(exc).__name__}: {exc}"
            return False
        finally:
            inbound.publish_kill_ack(chat_id, op_id, ok=verified is True, reason=reason)

    async def signal_turn_cancel(self, chat_id: str, turn_id: str) -> str:
        live = self._live.get(chat_id)
        if live is None or live.handle is None:
            if live is None:
                this_gw = routing.this_gateway_id()
                owner = await asyncio.to_thread(routing.owner_of, chat_id)
                if owner is not None and owner != this_gw:
                    await inbound.publish_control(chat_id, "cancel", extra={"turn_id": turn_id, "signal_only": "1"})
                    return CANCEL_PUBLISHED
            return CANCEL_NO_RUNNER
        payload = json.dumps({"type": "cancel", "turn_id": turn_id}) + "\n"
        async with live._stdin_lock:
            if turn_id not in live.turns_undone:
                return CANCEL_TURN_CHANGED
            live.handle.stdin.write(payload.encode("utf-8"))
            await live.handle.stdin.drain()
        return CANCEL_DELIVERED

    @staticmethod
    async def _within(awaitable: Any, timeout: float) -> bool:
        task = asyncio.ensure_future(awaitable)
        try:
            done, _pending = await asyncio.wait({task}, timeout=timeout)
        except BaseException:
            task.cancel()
            raise
        if task not in done:
            task.cancel()
            task.add_done_callback(lambda t: t.cancelled() or t.exception())
            return False
        if task.cancelled():
            return False
        if task.exception() is not None:
            logger.warning("stop teardown: a harvest step failed", exc_info=task.exception())
            return False
        return True

    async def _harvest_for_stop(self, chat_id: str, turn_id: str, in_flight: asyncio.Task | None) -> None:
        deadline = agent_run_cancel.teardown_deadline_seconds()
        in_flight_budget = max(0.05, deadline * 0.4)
        final_budget = max(0.05, deadline * 0.1)
        cancel_budget = max(0.05, deadline * 0.05)
        if in_flight is not None:
            await asyncio.wait({in_flight}, timeout=in_flight_budget)
            if not in_flight.done():
                logger.warning(
                    "stop teardown: cancelling the in-flight harvest of %s (turn %s); outputs not yet uploaded are lost",
                    chat_id,
                    turn_id,
                )
                in_flight.cancel()
                await asyncio.wait({in_flight}, timeout=cancel_budget)
        if not await self._within(self.harvest_session_now(chat_id), final_budget):
            logger.warning(
                "stop teardown: the final harvest of %s (turn %s) did not finish; proceeding", chat_id, turn_id
            )

    async def _finish_settled_stop_teardown(self, chat_id: str, live: LiveSession) -> None:
        async with self._get_session_lock(chat_id):
            if self._live.get(chat_id) is not live or live.state != SessionState.DEAD:
                return
            if not live.stop_teardown_pending or not await self._durable.teardown_settled(live):
                return
            if await self._durable.stop_unconfirmed(live):
                if not live.stop_strand_warned:
                    live.stop_strand_warned = True
                    logger.warning(
                        "stop of %s ended without proof that its sandbox stopped; the session stays registered "
                        "until it is reconnected or this gateway restarts",
                        chat_id,
                    )
                return
            live.cancel_teardown_pending = False
            live.stop_teardown_pending = False
            await self._release_sinks_after_stop(live)
            await self._kill_locked(chat_id, reason="stop_teardown", sandbox_destroyed=live.stop_teardown_verified)

    async def _release_sinks_after_stop(self, live: LiveSession) -> None:
        try:
            await self._broadcast(live, {"type": "done", "completion": COMPLETION_UNVERIFIED})
        except Exception:
            logger.warning("stop teardown: the terminal frame for %s could not be sent", live.chat_id, exc_info=True)
        sinks = [entry.sink for entry in live.sinks]
        live.sinks = []
        for sink in sinks:
            try:
                await sink.close(code=STOP_RECONNECT_CLOSE_CODE, reason="stop_teardown")
            except TypeError:
                await self._safe_close(sink)
            except Exception:
                logger.debug("stop teardown: closing a sink of %s failed", live.chat_id, exc_info=True)

    async def stop_turn_teardown(self, chat_id: str, op_id: str = "", *, turn_id: str) -> bool:
        recovered = False
        interrupted: BaseException | None = None
        try:
            async with self._get_session_lock(chat_id):
                closed_by_us = chat_id not in self._harvest_closed
                in_flight = self._close_harvests(chat_id)
                try:
                    await self._harvest_for_stop(chat_id, turn_id, in_flight)
                    live = self._live.get(chat_id)
                    barrier = live._stdin_lock if live is not None else contextlib.nullcontext()
                    async with barrier:
                        try:
                            recovered = await self._durable.escalate_stop(chat_id, turn_id, live)
                        except BaseException as exc:
                            interrupted = exc
                            logger.warning(
                                "stop escalation for %s was interrupted; reconciling", chat_id, exc_info=True
                            )
                        if not recovered and live is not None and live.stop_teardown_pending:
                            recovered = await self._durable.stop_confirmed(chat_id, turn_id)
                    if live is not None and self._live.get(chat_id) is live:
                        if recovered:
                            live.cancel_teardown_pending = False
                            live.stop_teardown_pending = False
                            await self._release_sinks_after_stop(live)
                            await self._kill_locked(
                                chat_id, reason="stop_teardown", sandbox_destroyed=live.stop_teardown_verified
                            )
                        elif live.state != SessionState.DEAD:
                            live.cancel_teardown_pending = False
                            live.stop_teardown_pending = False
                finally:
                    if closed_by_us:
                        self._harvest_closed.discard(chat_id)
            if interrupted is not None and not isinstance(interrupted, Exception):
                raise interrupted
            return recovered
        except Exception:
            logger.exception("stop teardown failed for %s", chat_id)
            return False
        finally:
            inbound.publish_kill_ack(chat_id, op_id, ok=recovered, reason="" if recovered else "stop_not_applied")

    async def terminate_unowned_for_cancel(self, chat_id: str, *, turn_id: str | None, run_id: str | None) -> bool:
        async with self._get_session_lock(chat_id):
            if chat_id in self._live:
                return False
            if getattr(self._runtime_for_session(chat_id).provider, "verifies_termination", False) is not True:
                return False
            try:
                async with self._proven_cancel_target(chat_id, turn_id, run_id) as (sandbox_id, reason):
                    if sandbox_id is None:
                        logger.info("unowned cancel teardown of %s refused: %s", chat_id, reason)
                        return False
                    verified = await self._terminate_within_deadline(sandbox_id)
            except Exception:
                logger.warning("cancel teardown: revalidating %s failed", chat_id, exc_info=True)
                return False
            if verified is not True:
                return False
            try:
                await asyncio.to_thread(agent_run_cancel.confirm_session_cancels, chat_id)
            except Exception:
                logger.warning(
                    "cancel teardown: confirming the stop of %s failed; the sweep retries", chat_id, exc_info=True
                )
                return False
            await asyncio.to_thread(self._repo.clear_sandbox_ref, chat_id)
            self._run_dispatch.pop((chat_id, turn_id), None)
            return True

    def _capture_bound_turn_end(self, live: LiveSession, turn_id: str | None) -> None:
        error_kind = live.turn_error_kind or live.last_turn_outcome or "no_answer"
        self._capture_bound_turn(
            live, turn_id, TURN_ERROR, error_kind=error_kind, error_message=live.turn_error_message or error_kind
        )

    def _persist_bound_answer(self, live: LiveSession, frame: dict, turn_id: str | None) -> agent_job_turns.BoundWrite:
        if self._agent_job_turns.get(live.chat_id, turn_id) is None:
            return agent_job_turns.BoundWrite.UNBOUND
        content = frame.get("content", "")
        if live.turn_error_kind and not content and not frame.get("interrupted_reason"):
            self._capture_bound_turn_end(live, turn_id)
            return agent_job_turns.BoundWrite.REJECTED
        repo = agent_job_turns.protocol_repo()
        if repo is None:
            return agent_job_turns.BoundWrite.UNBOUND
        if live.turn_error_kind:
            error_kind = live.turn_error_kind
            error_message = live.turn_error_message or error_kind
            envelope = self._capture_bound_turn(
                live, turn_id, TURN_ERROR, error_kind=error_kind, error_message=error_message
            )
        else:
            error_kind = error_message = None
            envelope = self._capture_bound_turn(live, turn_id, TURN_FINAL, answer=content)
        if envelope is None:
            logger.info("agent job turn %s of %s already settled; answer frame not persisted", turn_id, live.chat_id)
            return agent_job_turns.BoundWrite.REJECTED
        try:
            message_id = repo.record_final_answer(
                envelope.chat_id,
                envelope.turn_id,
                envelope.job_id,
                envelope.generation,
                content=content,
                **{name: frame.get(name) for name in _ANSWER_FRAME_FIELDS},
                unattended_denials=envelope.unattended_denials,
                unattended_denied_tool=envelope.unattended_denied_tool,
                error_kind=error_kind,
                error_message=error_message,
            )
        except Exception:
            logger.exception("agent job %s: persisting the final answer failed for %s", envelope.job_id, live.chat_id)
            return agent_job_turns.BoundWrite.REJECTED
        if message_id is None:
            logger.info(
                "agent job %s: answer for %s refused by the generation fence; not persisted",
                envelope.job_id,
                live.chat_id,
            )
            return agent_job_turns.BoundWrite.REJECTED
        return agent_job_turns.BoundWrite.WRITTEN

    def _interrupt_bound_turns(self, live: LiveSession, reason: str) -> None:
        for turn_id in dict.fromkeys([*live.turns_undone, live.turn_id]):
            if self._agent_job_turns.get(live.chat_id, turn_id) is None:
                continue
            self._capture_bound_turn(live, turn_id, TURN_INTERRUPTED, error_kind=reason)
            self._schedule_bound_outcome(live.chat_id, turn_id)

    def _schedule_bound_outcome(self, chat_id: str, turn_id: str | None) -> None:
        envelope = self._agent_job_turns.take(chat_id, turn_id) if turn_id else None
        if envelope is None:
            return
        key = (envelope.job_id, envelope.generation)
        tasks = self._agent_job_turns.tasks
        if key in tasks:
            return
        task = asyncio.create_task(self._process_bound_outcome(envelope))
        tasks[key] = task

        def _forget(done_task: asyncio.Task, key: tuple[str, int] = key) -> None:
            if tasks.get(key) is done_task:
                tasks.pop(key, None)

        task.add_done_callback(_forget)

    async def _process_bound_outcome(self, envelope: agent_job_turns.TurnEnvelope) -> None:
        try:
            await asyncio.to_thread(agent_job_turns.record_envelope, envelope)
        except Exception:
            logger.exception("agent job %s: recording the turn outcome failed", envelope.job_id)
        await self._await_turn_harvest(envelope.chat_id)
        try:
            await agent_job_turns.agent_job_outcome_processor()(envelope)
        except Exception:
            logger.exception("agent job %s: outcome processing failed", envelope.job_id)

    async def _await_turn_harvest(self, chat_id: str) -> None:
        while True:
            task = self._harvest_tasks.get(chat_id)
            if task is None or task.done():
                break
            await asyncio.wait({task})
        async with self.harvest_gate(chat_id):
            return

    async def _turn_is_job_bound(self, chat_id: str, turn_id: str | None) -> bool:
        if not turn_id:
            return False
        if self._agent_job_turns.get(chat_id, turn_id) is not None:
            return True
        try:
            return await agent_job_turns.binding_for_turn(chat_id, turn_id) is not None
        except Exception:
            logger.warning("agent job binding lookup for %s failed; not redelivering", chat_id, exc_info=True)
            return True

    async def _refuse_if_job_session_busy(self, chat_id: str, turn_id: str | None) -> None:
        row = await agent_job_turns.refuse_if_job_session_busy(chat_id, turn_id)
        if row is not None and row["state"] in agent_job_turns.LIVE_BINDING_STATES:
            self._agent_job_turns.remember(agent_job_turns.bound_turn_from_row(row))

    async def _refuse_foreign_turn_at_delivery(self, chat_id: str, turn_id: str | None) -> None:
        if self._agent_job_turns.get(chat_id, turn_id) is not None:
            return
        try:
            row = await agent_job_turns.open_binding_for_chat(chat_id)
        except Exception:
            logger.warning("agent job binding lookup for %s failed at delivery; delivering", chat_id, exc_info=True)
            return
        if row is None or row["state"] not in agent_job_turns.LIVE_BINDING_STATES:
            return
        if row["turn_id"] != turn_id:
            raise agent_job_turns.JobSessionBusy(chat_id, row["job_id"])
        self._agent_job_turns.remember(agent_job_turns.bound_turn_from_row(row))

    async def holds_user_message(self, chat_id: str) -> bool:
        messages = await asyncio.to_thread(self._repo.list_messages, chat_id)
        return any(message.role == "user" for message in messages)

    async def _forwarded_turn_refused(self, chat_id: str, turn_id: str | None) -> bool:
        try:
            await self._refuse_if_job_session_busy(chat_id, turn_id)
        except agent_job_turns.JobSessionBusy as busy:
            logger.info("inbound consumer: dropping a forwarded message for %s (agent job %s)", chat_id, busy.job_id)
            return True
        except Exception:
            logger.warning(
                "inbound consumer: agent job binding lookup for %s failed; delivering", chat_id, exc_info=True
            )
            return False
        return False

    async def _rebind_jobs_for_takeover(self, chat_id: str) -> None:
        repo = agent_job_turns.protocol_repo()
        if repo is None:
            return
        owner = routing.this_gateway_id()
        moved = await asyncio.to_thread(repo.rebind_chat, chat_id, owner, agent_job_turns.BINDING_LEASE_S)
        if moved is None:
            raise agent_job_turns.TakeoverDeferred(chat_id)
        for row in moved:
            if not row["turn_id"]:
                continue
            self._agent_job_turns.forget(chat_id, row["turn_id"])
            self._agent_job_turns.remember(
                agent_job_turns.BoundTurn(
                    chat_id=chat_id,
                    turn_id=row["turn_id"],
                    job_id=row["job_id"],
                    generation=int(row["generation"]),
                    owner_gateway=owner,
                )
            )
            self._agent_job_turns.capture(
                agent_job_turns.TurnEnvelope(
                    chat_id=chat_id,
                    turn_id=row["turn_id"],
                    job_id=row["job_id"],
                    generation=int(row["generation"]),
                    kind=TURN_INTERRUPTED,
                    error_kind="gateway_handover",
                )
            )
            self._schedule_bound_outcome(chat_id, row["turn_id"])

    async def _renew_bound_turns(self) -> None:
        repo = agent_job_turns.protocol_repo()
        if repo is None:
            return
        owner = routing.this_gateway_id()
        for bound in self._agent_job_turns.running_here(owner):
            try:
                renewed = await asyncio.to_thread(
                    repo.renew, bound.job_id, bound.generation, owner, agent_job_turns.BINDING_LEASE_S
                )
            except Exception:
                logger.warning("agent job %s: binding lease renewal failed", bound.job_id, exc_info=True)
                continue
            if not renewed:
                self._agent_job_turns.forget(bound.chat_id, bound.turn_id)
                agent_job_turns.admission.release(bound.job_id)

    async def _settle_bound_outcomes(self, remaining: float | None) -> None:
        tasks = [t for t in self._agent_job_turns.tasks.values() if not t.done()]
        if not tasks:
            return
        budget = None if remaining is None else max(remaining, 0.0)
        grace = (
            agent_job_turns.OUTCOME_CANCEL_GRACE_S
            if budget is None
            else min(agent_job_turns.OUTCOME_CANCEL_GRACE_S, budget / 2)
        )
        _done, pending = await asyncio.wait(tasks, timeout=None if budget is None else budget - grace)
        for task in pending:
            task.cancel()
        if pending:
            logger.warning("chat shutdown: %d agent job outcome(s) not processed within the drain budget", len(pending))
            _settled, stuck = await asyncio.wait(pending, timeout=grace) if grace > 0 else (set(), pending)
            if stuck:
                logger.warning("chat shutdown: %d agent job outcome task(s) did not stop after cancel", len(stuck))

    @staticmethod
    def _msg_window_key(sender: str) -> str:
        """Coordination-backend counter key for `sender`'s hourly message-rate
        window, bucketed by UTC hour (fixed window, not the previous
        per-process sliding window — see ``send_user_message``).

        Disclosure: fixed UTC-hour windows, not sliding — a sender can send
        up to the full ``rate_messages_per_hour`` quota right before an hour
        boundary (e.g. at :59) and another full quota right after it (at
        :00), so up to ~2x the configured hourly rate can land in a short
        burst straddling the boundary. This is standard fixed-window
        limiter behavior (traded for statelessness across restarts/replicas
        via the coordination backend) and is a looser, not stricter, bound
        than the sliding window it replaced.
        """
        hour_bucket = datetime.now(UTC).strftime("%Y%m%d%H")
        return f"chat-msgs:{sender}:{hour_bucket}"

    # --- public API used by app/api/chat.py and services/slack_bot/ -------

    #: Shared-KV key for a profiled session's profile + rendered context.
    #: The two dictionaries above are process-local, and a WebSocket may
    #: attach through a gateway other than the one that created the session;
    #: that gateway spawns the sandbox and would otherwise materialize the
    #: plain workspace instead of the profile (a builder session without its
    #: draft, candidates or patch contract). Not a schema change: the value
    #: is spawn-time only, like the dictionaries, and expires with the TTL.
    _PROFILE_KV_PREFIX = PROFILE_KV_PREFIX
    _PROFILE_KV_TTL_SEC = 24 * 3600

    def _share_profile(self, chat_id: str, profile: str, context: str | None) -> None:
        try:
            coordination().kv_set(
                self._PROFILE_KV_PREFIX + chat_id,
                json.dumps({"profile": profile, "context": context or ""}),
                ttl_s=self._PROFILE_KV_TTL_SEC,
            )
        except CoordinationUnavailable:
            # Fail open: the creating gateway still has the dictionaries, so
            # a same-gateway attach is unaffected; a cross-gateway attach
            # degrades to the plain workspace, which is what it did before.
            logger.warning("chat: could not share the profile of session %s across gateways", chat_id)

    def _rebuild_profile_context(self, session: ChatSession, profile: str) -> str | None:
        """See :func:`app.chat.profile_context.rebuild_profile_context` —
        the shared implementation the kai-agent workspace uses too."""
        from app.chat.profile_context import rebuild_profile_context

        return rebuild_profile_context(session, profile)

    def _forget_profile(self, chat_id: str) -> None:
        try:
            coordination().kv_delete(self._PROFILE_KV_PREFIX + chat_id)
        except CoordinationUnavailable:
            pass

    async def _sweep_channel_turns(self) -> None:
        try:
            from app.chat import channel_turns

            await channel_turns.sweep_channel_turns(self)
        except Exception:
            logger.warning("channel turn sweep failed", exc_info=True)

    def channel_workdir_ids(self) -> list[str]:
        return self._workdir_mgr.channel_session_ids()

    def purge_channel_workdir(self, chat_id: str) -> None:
        self._workdir_mgr.purge_channel_session_dir(chat_id)

    def _leaving_computer(self, live: LiveSession | None, session: Any) -> bool:
        from src.computers import config as computers_config

        return not computers_config.enabled() and self._is_computer_session(live, session)

    async def _refuse_if_computers_off(self, chat_id: str, live: LiveSession | None) -> None:
        from src.computers import config as computers_config

        if computers_config.enabled():
            return
        if live is not None:
            leaving = self._leaving_computer(live, None)
        else:
            session = await asyncio.to_thread(self._repo.get_session, chat_id)
            leaving = session is not None and self._leaving_computer(None, session)
        if leaving:
            raise SessionComputersDisabled(chat_id)

    def _is_computer_session(self, live: LiveSession | None, session: Any) -> bool:
        if live is not None and (
            getattr(live, "provider_kind", None) == "computer"
            or str(getattr(getattr(live, "handle", None), "sandbox_id", "")).startswith(COMPUTER_SANDBOX_PREFIX)
        ):
            return True
        return str(getattr(session, "sandbox_id", None) or "").startswith(COMPUTER_SANDBOX_PREFIX)

    def channel_seat_ids(self) -> list[str]:
        return [chat_id for chat_id, live in list(self._live.items()) if getattr(live, "channel_seat", False)]

    async def _is_channel_seat_session(self, chat_id: str) -> bool:
        live = self._live.get(chat_id)
        if live is not None:
            return getattr(live, "channel_seat", False)
        session = await asyncio.to_thread(self._repo.get_session, chat_id)
        return session is not None and bool(getattr(session, "channel_thread_id", None))

    def _preserve_runtime_workspace(self, session: ChatSession) -> bool:
        return (
            self._current_runtime() == "docker"
            or bool(runtime_handoff.runtime_state(session.id))
            or not runtime_handoff.is_engine_born(session.id)
        )

    def _prepare_channel_session_dir(self, session: ChatSession) -> Path:
        from app.chat.channel_turns import channel_claude_md

        options = {"reuse": True} if self._preserve_runtime_workspace(session) else {}
        return self._workdir_mgr.prepare_channel_session_dir(session.id, channel_claude_md(session), **options)

    async def create_session(
        self,
        *,
        user_email: str,
        surface: Surface,
        slack_channel_id: str | None = None,
        slack_thread_ts: str | None = None,
        title: str | None = None,
        profile: str | None = None,
        profile_subject_id: str | None = None,
        agent_id: str | None = None,
        preview_skill: dict | None = None,
        profile_context: str | None = None,
        delegation_depth: int = 0,
        profile_context_json: dict | None = None,
        memory_off: bool = False,
        keep_session_ids: set[str] | None = None,
        origin: str | None = None,
        delegated_from: str | None = None,
        private: bool = False,
    ) -> ChatSession:
        """``keep_session_ids``: sessions the empty-session sweep below must
        spare for THIS create even though they are neither live nor the
        new row — open-in-full-chat names the companion it is copying,
        whose runner it may just have released (an empty companion would
        otherwise be archived under the reader by the very create that
        copies it).

        ``profile_context`` is the RENDERED context text (spawn-time only,
        shared through the KV); ``profile_context_json`` is the companion's
        durable binding, persisted on the row (0171) and authoritative over
        the former for that profile — see ``app/chat/artifact_companion.py``."""
        if agent_id:
            from src.voice.instructions import assert_email_may_use

            await asyncio.to_thread(assert_email_may_use, user_email, agent_id)
        if not self._config.enabled:
            raise RuntimeError("chat.enabled is false")
        from src.workflows.agent_claims import assert_managed_session_allowed

        assert_managed_session_allowed(agent_id, profile_context_json)
        self._refuse_if_shutting_down("create a session")
        # intentional: no await between SELECT and INSERT — Slack uniqueness without DB partial unique index
        if surface == Surface.SLACK_DM and slack_channel_id:
            existing = self._repo.get_slack_dm_session(slack_channel_id)
            if existing is not None:
                return existing
        if surface == Surface.TEAMS_DM:
            existing = self._repo.get_teams_dm_session(user_email)
            if existing is not None:
                return existing
        if surface == Surface.SLACK_THREAD and slack_channel_id and slack_thread_ts:
            existing = self._repo.get_slack_thread_session(slack_channel_id, slack_thread_ts, user_email)
            if existing is not None:
                return existing
        # ONE enumeration for the two questions this method asks about the
        # user's other sessions — how many are in use (the cap) and which ones
        # the empty-session GC below must spare. Both are "is anyone using
        # this?", and asking twice would double the coordination probes per
        # create as well as let the two answers drift.
        open_ids, open_ids_complete = self._open_session_ids(user_email)
        # `open_ids` answers "is anyone using this session" — also the set
        # the empty-session GC below must spare, unfiltered. The cap asks a
        # narrower question, "is it doing anything right now" (TEAG-214 /
        # #2833): a finished conversation left open in a tab, or one waiting
        # on a question card, used to hold a slot for as long as its sandbox
        # stayed unpaused — sometimes the whole 30-minute question timeout,
        # sometimes indefinitely. Filtering here, not inside
        # `_open_session_ids`, leaves the GC's own set exactly as wide as it
        # was: it only ever archives EMPTY (zero-message) sessions, and every
        # id this filter drops already had at least one turn.
        # Review follow-up on #2862 ("New conversations bypass pending
        # resume slots"): a concurrent send_user_message/deliver_question_
        # answer resuming a DIFFERENT idle conversation of this same user
        # may be holding a reservation (`self._resuming_chat_ids`) for a
        # turn that has not started yet — session_counts_toward_cap alone
        # cannot see that, so this create must count it too, and check it
        # under the SAME per-user lock the resume path checks-and-reserves
        # under, or the two could still race each other the same way two
        # concurrent resumes used to (see _enforce_concurrency_cap_on_resume).
        from app.chat.tool_runtime import running_session_ids

        async with self._get_cap_lock(user_email):
            active_ids = self._cap_counted_ids(open_ids | running_session_ids(user_email))
            active = len(active_ids)
            # Resolved per create, not read off the boot config — an admin who
            # raises the cap in /admin/server-config must not have to restart the
            # app (which kills every running conversation) to hand out the slot.
            # See app/chat/config.concurrency_cap.
            cap = concurrency_cap_for(self._config, user_email)
            if active >= cap:
                raise ConcurrencyCapHit(
                    f"user {user_email} has {active} active sessions; cap = {cap}",
                    active=active,
                    cap=cap,
                    # Sorted so the refusal names the same conversations in the
                    # same order on a retry — a set's iteration order is not, and
                    # a list that reshuffles between two identical refusals reads
                    # as two different facts.
                    session_ids=tuple(sorted(active_ids)),
                )
        from app.chat.profile_context import profile_subject_is_exclusive

        if profile and profile_subject_id and profile_subject_is_exclusive(profile):
            # One live builder conversation per draft. Two tabs on the same
            # one each create a session, both leave the rail, and the lookup
            # hands back only the newest — so the older transcript was
            # reachable from nowhere (Devin Review, #2736). Releasing before
            # the insert hands it back to the archive, where its owner can
            # still read it, and leaves exactly one conversation current.
            # Best-effort: a failure here must not refuse a conversation.
            #
            # Gated on `profile_subject_is_exclusive`: `release_profile_
            # subject` archives EVERY session carrying this subject with no
            # user/profile filter, which is only safe for a subject with one
            # owner and one live conversation about it (the agent builder's
            # draft). A profile like `artifact-discuss`, whose subject (the
            # artifact) many different users hold their own conversation
            # about, must never call it — that would archive a stranger's
            # transcript the moment another reader opened Discuss on the same
            # artifact.
            try:
                self._repo.release_profile_subject(profile_subject_id)
            except Exception:
                logger.warning(
                    "chat: could not release the earlier builder conversations of %s",
                    profile_subject_id,
                    exc_info=True,
                )
        created = self._repo.create_session(
            user_email=user_email,
            surface=surface,
            slack_channel_id=slack_channel_id,
            slack_thread_ts=slack_thread_ts,
            title=title,
            agent_id=agent_id,
            # uuid-shaped on engine instances — see engine_session_id.
            session_id=engine_session_id(self._config),
            # Persisted, unlike the spawn-time profile state below: this is
            # what keeps a builder conversation out of the rail and findable
            # from the thing it builds, across a reload and a restart (0145).
            profile=profile,
            profile_subject_id=profile_subject_id,
            # Track C7: the depth-1 delegation guard's input. Persisted so a
            # rebuilt LiveSession reads it back (`_delegation_depth_of`).
            delegation_depth=delegation_depth,
            profile_context=profile_context_json,
            origin=origin if origin is not None else _default_origin_for_surface(surface, agent_id),
            memory_off=memory_off,
            **_delegation_link(delegated_from, private),
        )
        # Record it in-process only where the backend cannot and the
        # fail-closed fallback would get it wrong — in practice an agent-API
        # session at depth 0 — so ordinary sessions add no entry.
        if created.delegation_depth is None and self._delegation_depth_of(created) != delegation_depth:
            self._unpersisted_delegation_depth[created.id] = delegation_depth
        if profile is not None:
            self._session_profiles[created.id] = profile
            if profile_context:
                self._session_profile_contexts[created.id] = profile_context
            self._share_profile(created.id, profile, profile_context)
        if preview_skill:
            self._session_preview_skills[created.id] = preview_skill
        # Garbage-collect orphan empty sessions for this user on every
        # web-surface create. Clicking "+ New chat" repeatedly was
        # accumulating ten-plus 'Untitled chat' rows in the sidebar
        # because each click POSTs a new session but the previous
        # empty one was never archived. Soft-archive prior empties
        # only — never touch sessions with real messages. Slack
        # surfaces de-dupe upstream, so only run this on WEB.
        #
        # An ORPHAN is an empty session nobody is holding. An empty session
        # somebody has OPEN is not one, and archiving it is how a live
        # conversation disappeared from its owner's history for good: a
        # second browser tab (or a second window on another gateway) holds a
        # session that has not been typed into yet, this sweep archived it,
        # the tab then filled it with real turns — and nothing un-archives a
        # row, so the rail never showed it again while the transcript kept
        # growing in /admin/sessions. Protect everything live, here and on
        # every other gateway, and the sweep still collects what it was
        # written for: the empties of tabs that are gone.
        #
        # And it does not run at all when we could not find out what is live
        # elsewhere. The cap fails OPEN on a coordination outage (refusing to
        # start a conversation because a lease store is down is the worse
        # error), but this sweep must fail CLOSED for the same reason: an
        # incomplete answer here is a list of sessions to ARCHIVE, and the
        # cost of skipping a sweep is some `Untitled chat` rows until the next
        # create, against a conversation stranded for good (Devin review on
        # this PR).
        if surface == Surface.WEB and open_ids_complete:
            try:
                self._repo.archive_empty_user_sessions(
                    user_email,
                    surface=Surface.WEB,
                    exclude_ids={created.id, *open_ids, *(keep_session_ids or ())},
                )
            except Exception:
                logger.exception(
                    "archive_empty_user_sessions failed for %s; not fatal",
                    user_email,
                )
        elif surface == Surface.WEB:
            logger.warning(
                "skipping the empty-session sweep for %s: could not enumerate what is live on other gateways",
                user_email,
            )
        return created

    async def ensure_main_conversation(self, *, user_email: str, agent_id: str) -> tuple[ChatSession, bool]:
        from src.repositories import agent_conversation_repo
        from src.voice.instructions import assert_email_may_use

        await asyncio.to_thread(assert_email_may_use, user_email, agent_id)
        if not self._config.enabled:
            raise RuntimeError("chat.enabled is false")
        self._refuse_if_shutting_down("create a session")
        return await asyncio.to_thread(
            agent_conversation_repo().ensure_main,
            user_email=user_email,
            agent_id=agent_id,
            session_id=engine_session_id(self._config),
        )

    async def _refuse_revoked_main_conversation(self, chat_id: str) -> None:
        try:
            await refuse_revoked_main_conversation(self._repo, chat_id)
        except RuntimeError:
            await self.evict_main_conversation_sinks(chat_id)
            raise

    async def _evict_if_main_revoked(self, chat_id: str) -> None:
        from app.chat.agent_conversations import is_agent_thread, main_conversation_runnable

        session = await asyncio.to_thread(self._repo.get_session, chat_id)
        if is_agent_thread(session) and not await asyncio.to_thread(main_conversation_runnable, session):
            await self.evict_main_conversation_sinks(chat_id)

    async def evict_main_conversation_sinks(self, chat_id: str) -> None:
        live = self._live.get(chat_id)
        if live is None:
            return
        entries = list(live.sinks)
        for entry in entries:
            try:
                await entry.sink.send_json(
                    {
                        "type": "error",
                        "kind": "agent_access",
                        "message": "You no longer have access to this agent.",
                    }
                )
            except Exception:
                logger.debug("revocation notice not delivered for %s", chat_id)
            try:
                await entry.sink.close()
            except Exception:
                logger.debug("closing a revoked sink failed for %s", chat_id)
            await self.detach_sink(chat_id, entry.sink)

    def _is_agent_thread_id(self, chat_id: str) -> bool:
        from app.chat.agent_conversations import is_agent_thread

        return is_agent_thread(self._repo.get_session(chat_id))

    def _mark_segment_due(self, chat_id: str) -> None:
        from src.repositories import agent_conversation_repo

        try:
            agent_conversation_repo().mark_segment_due(chat_id)
        except Exception:
            logger.warning("could not mark the segment of %s for renewal", chat_id, exc_info=True)

    async def renew_conversation_segment(self, chat_id: str) -> bool:
        from app.chat.agent_conversations import is_agent_thread, main_conversation_runnable
        from src.repositories import agent_conversation_repo

        async with self._get_session_lock(chat_id):
            session = await asyncio.to_thread(self._repo.get_session, chat_id)
            if session is None or not is_agent_thread(session):
                return False
            live = self._live.get(chat_id)
            if live is not None and live.turn_in_flight:
                return False
            if not await asyncio.to_thread(main_conversation_runnable, session):
                return False
            token_cap = self._config.max_session_tokens
            total = await asyncio.to_thread(self._repo.session_total_tokens, chat_id)
            tokens_due = token_cap > 0 and total - session.thread_segment_token_base >= token_cap
            seconds_cap = self._config.max_session_seconds
            started = session.thread_segment_started_at
            time_due = started is None
            if not time_due and seconds_cap > 0:
                if live is not None:
                    active_total = live.active_seconds_accum
                    if live.state == SessionState.ACTIVE:
                        active_total += time.monotonic() - live.active_since
                    time_due = active_total > seconds_cap
                if not time_due and (live is not None or session.sandbox_id is not None):
                    time_due = (datetime.now(UTC) - started).total_seconds() > seconds_cap
            tools_due = False
            if live is not None:
                current_tools = _current_tool_fingerprint()
                tools_due = (
                    current_tools is not None
                    and live.tool_set_fingerprint != current_tools
                    and (live.tool_set_fingerprint is not None or live.completed_turn_seen)
                    and bool(live.sinks)
                    and not live.turns_undone
                )
            if not tokens_due and not time_due and not tools_due:
                return False
            sinks = list(live.sinks) if live is not None else []
            if not await self._restart_runtime_locked(chat_id, session, reason="segment_renewal"):
                return False
            await asyncio.to_thread(agent_conversation_repo().start_segment, chat_id, total)
            write_audit(
                user_email=session.user_email,
                action="chat.session_segment_renewed",
                details={
                    "session_id": chat_id,
                    "reason": "tokens" if tokens_due else "active_time" if time_due else "tool_set",
                },
            )
            await self._reseat_sinks_locked(chat_id, sinks)
            return True

    async def _restart_runtime_locked(self, chat_id: str, session: ChatSession, *, reason: str) -> bool:
        fixed_retired = _requires_verified_retirement(session)
        if self._live.get(chat_id) is not None:
            try:
                await self._kill_locked(chat_id, reason=reason)
            except SessionRuntimeUnavailable:
                if fixed_retired:
                    return False
                raise
        elif fixed_retired:
            if not await self._retire_fixed_refs(session):
                return False
        elif session.sandbox_id is not None:
            owner = await asyncio.to_thread(routing.owner_of, chat_id)
            if owner is not None and owner != routing.this_gateway_id():
                await self._kill_locked(chat_id, reason=reason)
            else:
                try:
                    await self._provider.destroy(sandbox_id=session.sandbox_id)
                except Exception:
                    logger.warning("%s: destroying sandbox %s failed", reason, session.sandbox_id, exc_info=True)
                    return False
                await asyncio.to_thread(self._repo.clear_sandbox_ref, chat_id)
        if fixed_retired:
            retained = await asyncio.to_thread(self._repo.get_session, chat_id)
            if (
                retained is None
                or self._live.get(chat_id) is not None
                or (retained.sandbox_id, retained.runner_pid, retained.relay_protocol_version) != (None, None, None)
            ):
                return False
        retire = None if fixed_retired else getattr(self._provider, "retire_sandbox", None)
        if retire is not None:
            try:
                await retire(chat_id=chat_id)
                self._engine_retire_failures.pop(chat_id, None)
                self._remember_engine_tools(chat_id, _current_tool_fingerprint())
            except Exception:
                failures = self._engine_retire_failures.get(chat_id, 0) + 1
                logger.warning("%s: retiring the engine sandbox of %s failed", reason, chat_id, exc_info=True)
                if failures >= _ENGINE_RETIRE_MAX_FAILURES:
                    logger.warning("%s: giving up retiring the engine sandbox of %s", reason, chat_id)
                    self._engine_retire_failures.pop(chat_id, None)
                else:
                    self._engine_retire_failures[chat_id] = failures
        return True

    async def _reseat_sinks_locked(self, chat_id: str, sinks: list) -> LiveSession | None:
        if not sinks:
            return None
        fresh = await asyncio.to_thread(self._repo.get_session, chat_id)
        if fresh is None or self._live.get(chat_id) is not None:
            return None
        renewed = await self._spawn_live(fresh)
        for index, entry in enumerate(sinks):
            await self._seat_sink(renewed, entry.sink, is_primary=index == 0)
        return renewed

    async def clear_context(
        self, chat_id: str, *, sender_email: str | None = None, client_msg_id: str | None = None
    ) -> str | None:
        from app.chat.agent_conversations import is_agent_thread
        from app.chat.context_clear import (
            CLEAR_COMMAND,
            OWNED_ELSEWHERE_MESSAGE,
            RESTART_FAILED_MESSAGE,
            TURN_RUNNING_MESSAGE,
            ContextClearRefused,
            cleared_frame,
            marker_parts,
        )
        from src.repositories import agent_conversation_repo

        async with self._get_session_lock(chat_id):
            session = await asyncio.to_thread(self._repo.get_session, chat_id)
            if session is None:
                raise SessionNotFound(chat_id)
            if client_msg_id and (
                self._already_accepted(chat_id, client_msg_id)
                or await asyncio.to_thread(self._repo.get_message_by_client_msg_id, chat_id, client_msg_id) is not None
            ):
                return None
            live = self._live.get(chat_id)
            if use_pg() and await asyncio.to_thread(chat_turns_repo().list_pending_turns, chat_id):
                raise ContextClearRefused("turn_running", TURN_RUNNING_MESSAGE)
            if live is not None and (live.turn_in_flight or live.turns_undone):
                raise ContextClearRefused("turn_running", TURN_RUNNING_MESSAGE)
            if live is None:
                owner = await asyncio.to_thread(routing.owner_of, chat_id)
                if owner is not None and owner != routing.this_gateway_id():
                    raise ContextClearRefused("owned_elsewhere", OWNED_ELSEWHERE_MESSAGE)
            sinks = list(live.sinks) if live is not None else []
            if not await self._restart_runtime_locked(chat_id, session, reason="context_cleared"):
                raise ContextClearRefused("restart_failed", RESTART_FAILED_MESSAGE)
            await asyncio.to_thread(self._reset_outside_content, chat_id)
            if self._current_runtime() == "kai-agent":
                await asyncio.to_thread(runtime_handoff.start_fresh_engine_period, chat_id)
            sender = sender_email or session.user_email
            try:
                marker = await asyncio.to_thread(
                    self._repo.append_message,
                    session_id=chat_id,
                    role="system",
                    content=CLEAR_COMMAND,
                    parts=marker_parts(),
                    sender_email=sender,
                    client_msg_id=client_msg_id,
                )
            except DuplicateClientMessage:
                return None
            self._note_accepted(chat_id, client_msg_id)
            if is_agent_thread(session):
                total = await asyncio.to_thread(self._repo.session_total_tokens, chat_id)
                await asyncio.to_thread(agent_conversation_repo().start_segment, chat_id, total)
            try:
                renewed = await self._reseat_sinks_locked(chat_id, sinks)
            except BaseException:
                if client_msg_id:
                    self._accepted_msg_ids.pop((chat_id, client_msg_id), None)
                marker_id = getattr(marker, "id", None)
                if marker_id:
                    await asyncio.to_thread(self._repo.delete_message, chat_id, marker_id)
                raise
            write_audit(user_email=sender, action="chat.context_cleared", details={"session_id": chat_id})
            if renewed is not None:
                await self._broadcast(renewed, cleared_frame(marker))
                await self._broadcast(renewed, {"type": "done"})
                if await asyncio.to_thread(self._admin_writes_on):
                    await self._deliver_outside_content(renewed)
            return getattr(marker, "id", None)

    @staticmethod
    def _admin_writes_on() -> bool:
        from app.auth.admin_gate import chat_admin_writes_on

        return chat_admin_writes_on()

    @staticmethod
    def _reset_outside_content(chat_id: str) -> None:
        from src.repositories import chat_outside_content_repo

        try:
            chat_outside_content_repo().reset(chat_id)
        except RequiresPostgresBackend:
            return
        except Exception:
            logger.warning("outside content could not be reset for %s", chat_id, exc_info=True)

    async def create_action_session(self, *, user_email: str, agent_id: str, title: str | None = None) -> ChatSession:
        from src.agent_action_policy import ACTION_MODE_PROFILE
        from src.repositories import RequiresPostgresBackend, agent_action_policy_repo

        require_enforcing_provider(self._provider)
        try:
            policy = await asyncio.to_thread(agent_action_policy_repo().policy_for_agent, agent_id)
        except RequiresPostgresBackend as exc:
            raise ActionModeRefused(
                "action_mode_requires_postgres", "Actions need the Postgres app-state backend."
            ) from exc
        if not policy:
            raise ActionModeRefused("action_policy_missing", "This agent has no action policy.")
        return await self.create_session(
            user_email=user_email,
            surface=Surface.WEB,
            title=title,
            profile=ACTION_MODE_PROFILE,
            agent_id=agent_id,
            profile_context_json=action_binding(agent_id),
            memory_off=True,
            origin="session",
        )

    def _open_session_ids(self, user_email: str) -> tuple[set[str], bool]:
        """``user_email``'s live chat sessions ACROSS gateways — the set the
        empty-session GC must not archive, and the superset the per-user
        concurrency cap starts from (spec §3.2: cap = count of live chat
        leases per user). The cap itself counts a narrower thing: callers
        pass this result through :func:`session_counts_toward_cap` to drop
        the ones that are merely idle or awaiting an answer (TEAG-214 /
        #2833) — filtered on the way OUT of this method, never in the query
        below, so the GC's own "is anyone using this" set stays exactly as
        wide as it always was.

        One predicate for both, because they ask the same thing — is anyone
        using this session? — and a second copy of the answer is how the GC
        came to archive conversations somebody had open. Ids rather than a
        count for the same reason: the GC needs to name what it spares, and a
        count cannot.

        Local sessions keep the exact process-local predicate this has
        always had (NEW/ACTIVE/IDLE states, owner). On top of that, sessions of this
        user that are NOT in this process's ``self._live`` but whose
        ``chat:{id}`` routing lease is positively held by a DIFFERENT gateway
        belong here too — that is the lease-derived cross-replica term the
        routing leases (wave-2F task 1) finally enable. Enumeration goes
        through the user's non-archived session rows, one ``owner_of`` read each — bounded by the per-user session count,
        which the empty-session GC in ``create_session`` keeps small; chosen
        over a coordination counter because it has no increment/decrement
        drift to reconcile after crashes.

        Returns ``(ids, complete)``. ``complete`` is False when the
        cross-gateway term could not be read, and it exists because the two
        callers must react to that in OPPOSITE directions: the cap fails open
        (an unknown foreign count must not refuse a conversation), while the
        empty-session GC must fail closed (an incomplete answer is a list of
        rows to archive). Reporting it instead of silently degrading is what
        lets each caller choose — the same partial result quietly fed to both
        would archive conversations another gateway is holding.

        ``routing.owner_of`` already degrades to ``None`` on
        ``CoordinationUnavailable`` (each foreign candidate then simply drops
        out), and any repo/enumeration error is caught the same way. Under the
        default ``memory`` backend a foreign holder can never exist (single
        process), so the result is identical to the historical local-only
        count there, and ``complete`` is True.

        Known approximation: a foreign PAUSED session still renews its lease,
        so it is included here while a local PAUSED one is not — both uses err
        toward safety for sessions we cannot see the state of.
        """
        from app.chat.tool_runtime import running_session_ids

        live = dict(self._live)
        open_ids = {
            chat_id
            for chat_id, s in live.items()
            if s.state in (SessionState.NEW, SessionState.ACTIVE, SessionState.IDLE) and s.user_email == user_email
        } | running_session_ids(user_email)
        try:
            open_ids |= foreign_lease_session_ids(self._repo, user_email, skip_chat_ids=live)
        except Exception:
            logger.warning(
                "cross-gateway session lookup for %s failed — falling back to the local sessions",
                user_email,
                exc_info=True,
            )
            return open_ids, False
        return open_ids, True

    def _active_count_for_user(self, user_email: str) -> int:
        """How many sessions of ``user_email`` are live AND doing something —
        what the cap compares against. Starts from :meth:`_open_session_ids`,
        which owns the "is anyone using this" predicate, then narrows to the
        ones :func:`session_counts_toward_cap` says are not merely idle or
        awaiting an answer (TEAG-214 / #2833); a partial answer is used as-is
        here, since refusing a conversation over a coordination outage is the
        worse error."""
        open_ids, _ = self._open_session_ids(user_email)
        return len(self._cap_counted_ids(open_ids))

    def _cap_counted_ids(self, open_ids: set[str]) -> set[str]:
        return self._cap_split(open_ids)[0]

    def _cap_split(self, open_ids: set[str]) -> tuple[set[str], set[str]]:
        states = {chat_id: session_cap_state(chat_id, self._live.get(chat_id)) for chat_id in open_ids}
        counted = {chat_id for chat_id, state in states.items() if counts_toward_cap(state)}
        counted |= self._resuming_chat_ids & open_ids
        awaiting = {chat_id for chat_id, state in states.items() if state == "awaiting_answer"}
        return counted, awaiting - counted

    def cap_counted_session_ids(self, user_email: str) -> set[str]:
        open_ids, _ = self._open_session_ids(user_email)
        return self._cap_counted_ids(open_ids)

    def cap_session_ids(self, user_email: str) -> tuple[set[str], set[str]]:
        open_ids, _ = self._open_session_ids(user_email)
        return self._cap_split(open_ids)

    def cap_lock(self, user_email: str) -> asyncio.Lock:
        return self._get_cap_lock(user_email)

    def active_count_for_user(self, user_email: str) -> int:
        """Public wrapper over the private cap predicate so callers
        (e.g. /agnes-status) report exactly what create_session enforces."""
        return self._active_count_for_user(user_email)

    @property
    def config(self) -> ChatConfig:
        return self._config

    def list_live(self) -> list[LiveSession]:
        return list(self._live.values())

    def get_live(self, chat_id: str) -> LiveSession | None:
        """The live session for ``chat_id`` in THIS process, or ``None`` —
        public accessor for callers outside ``app.chat`` (e.g.
        ``app.api.agent_delegation``) that need a single session's
        bookkeeping (delegation depth/turn state) without enumerating
        every live session via :meth:`list_live`."""
        return self._live.get(chat_id)

    async def release_idle_on_computer(self, computer_id: str, agent_id: str | None = None) -> None:
        for chat_id, live in list(self._live.items()):
            if self._live_computer_id(live) != computer_id or live.state == SessionState.DEAD:
                continue
            if agent_id is None and live.turn_in_flight:
                continue
            if agent_id is not None and live.agent_id != agent_id:
                continue
            try:
                if agent_id is not None:
                    await self.kill(chat_id, reason="computer_released")
                elif live.state == SessionState.ACTIVE:
                    await self._pause_live(live, interrupt_reason="computer_released")
            except Exception:
                logger.warning(
                    "computer %s: conversation %s could not be released", computer_id, chat_id, exc_info=True
                )
        if agent_id is None:

            def load() -> dict | None:
                from src.repositories import computers_repo

                return computers_repo().get(computer_id)

            try:
                computer = await asyncio.to_thread(load)
                if computer is not None:
                    await self.pause_unowned_on_computer(computer)
            except Exception:
                logger.warning("computer %s: unowned sessions could not be paused", computer_id, exc_info=True)

    async def pause_unowned_on_computer(self, computer: dict, *, sightings: int = 1) -> list[str]:
        from app.chat import routing

        provider = getattr(self, "_computer_provider", None)
        if provider is None or computer.get("status") != "running":
            return []
        name = str(computer["incus_name"])
        seen: dict[tuple[str, str], int] = self.__dict__.setdefault("_unowned_computer_sessions", {})
        running = await provider.running_session_ids(name)
        for key in [key for key in seen if key[0] == computer["id"] and key[1] not in running]:
            del seen[key]
        paused: list[str] = []
        for session_id in running:
            key = (str(computer["id"]), session_id)
            if session_id in self._live or self.starting_on_computer(session_id):
                seen.pop(key, None)
                continue
            owner = await asyncio.to_thread(routing.owner_state, session_id)
            if not owner.resolved or owner.owner is not None:
                seen.pop(key, None)
                continue
            count = seen.get(key, 0) + 1
            if count < sightings:
                seen[key] = count
                continue
            seen.pop(key, None)
            if await self._pause_unowned_session(provider, name, session_id):
                paused.append(session_id)
        if paused:
            logger.info("computer %s: paused %d session(s) no gateway holds: %s", computer["id"], len(paused), paused)
        return paused

    async def _pause_unowned_session(self, provider: Any, name: str, session_id: str) -> bool:
        from app.chat import routing

        gateway_id = routing.this_gateway_id()
        async with self._get_session_lock(session_id):
            if session_id in self._live or self.starting_on_computer(session_id):
                return False
            if not await asyncio.to_thread(routing.claim_session, session_id, gateway_id, ttl_s=_ROUTING_LEASE_TTL_SEC):
                return False
            try:
                await provider.stop_session(name, session_id)
                try:
                    await asyncio.to_thread(self._repo.set_sandbox_paused_at, session_id, datetime.now(UTC))
                except Exception:
                    logger.warning("computer session %s: pause time not recorded", session_id, exc_info=True)
            finally:
                await asyncio.to_thread(routing.release_session, session_id, gateway_id)
        return True

    async def _pause_unowned_computer_sessions(self) -> None:
        if getattr(self, "_computer_provider", None) is None:
            return

        def running_computers() -> list[dict]:
            from src.repositories import computers_repo

            return [row for row in computers_repo().list_all() if row.get("status") == "running"]

        for computer in await asyncio.to_thread(running_computers):
            try:
                await self.pause_unowned_on_computer(computer, sightings=_UNOWNED_SESSION_SIGHTINGS)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.warning("computer %s: unowned session sweep failed", computer.get("id"), exc_info=True)

    def starting_on_computer(self, chat_id: str) -> bool:
        return chat_id in self.__dict__.get("_computer_spawns", ())

    @staticmethod
    def _live_computer_id(live: LiveSession) -> str | None:
        sandbox_id = getattr(live.handle, "sandbox_id", None)
        if live.provider_kind != "computer" or not isinstance(sandbox_id, str):
            return None
        from app.chat.computer_provider import parse_sandbox_id

        try:
            return parse_sandbox_id(sandbox_id)[0]
        except ValueError:
            return None

    async def wait_until_live(self, chat_id: str, *, timeout: float = 30.0) -> bool:
        """Block until ``chat_id`` is registered with a live, usable handle.

        ``attach()`` does not return for the lifetime of a session — it awaits
        the session's pump/wait tasks (see the ``asyncio.gather`` at the end of
        ``attach``). So request-less callers (the Slack bot) cannot ``await``
        attach() to learn when the session is ready: they schedule it
        fire-and-forget and then await *this*. Spawning the sandbox inside
        attach() takes several seconds — far longer than the fixed 0.1s sleep
        the callers used to rely on — so without this the immediately-following
        ``send_user_message`` races attach() and raises ``SessionNotFound``,
        silently dropping the user's first message.

        Returns True once the live session exists with a non-dead handle, or
        False if ``timeout`` elapses first. Polls the in-process registry; no
        external I/O.
        """
        loop = asyncio.get_event_loop()
        deadline = loop.time() + timeout
        while True:
            live = self._live.get(chat_id)
            if live is not None and live.handle is not None and live.state != SessionState.DEAD:
                return True
            if loop.time() >= deadline:
                return False
            await asyncio.sleep(0.1)

    def _refuse_if_shutting_down(self, what: str) -> None:
        """Raise :class:`ChatShuttingDown` once the drain has been armed.

        One helper rather than three inline checks so the entry points that
        can make a session live — create, attach, deliver — refuse with one
        message and one type."""
        if self._shutting_down:
            raise ChatShuttingDown(f"the chat server is shutting down; cannot {what}")

    async def shutdown(self, *, budget_s: float | None = None) -> None:
        """Gracefully shut down all live sessions.

        Called from ``app/main.py``'s lifespan teardown (#2480) — before that
        wiring this method existed but ran only in tests, so none of the
        behaviour below reached a real restart.

        When on_detach='pause', ACTIVE sessions are paused so they survive the
        restart (sandboxes preserve memory + running processes). When
        on_detach='kill' (or pause fails), the session is killed as before.

        Drain notice (robustness parity): a session whose turn is IN FLIGHT
        when the server goes down and is about to be KILLED would otherwise
        show the answer simply stop mid-generation with no explanation — the
        frontend keeps the composer wedged in the "running" state (it only
        clears on done/error/cancelled). Such sessions get a user-facing
        notice frame plus a ``done`` so the client can prompt a resend
        against the replacement process. The notice is deliberately NOT sent
        on the successful-pause path: pause snapshots the sandbox with the
        turn still running, so on reconnect ``_resume_live`` restarts the
        pump tasks and the in-flight turn finishes and delivers its frames —
        telling the user to resend there would be wrong and invite a
        duplicate turn. Best-effort and per-session isolated; a broadcast
        failure never blocks the rest of the drain.

        Arming the drain closes the manager to new work: every entry point
        that could make a session live afterwards raises
        :class:`ChatShuttingDown` (see there), and the loop below re-sweeps
        ``_live`` rather than walking one snapshot, so a caller that was
        already inside ``create_session``/``attach`` when the gate went up
        cannot leave a session with tasks and a sandbox behind the drain.

        ``budget_s`` bounds the WHOLE drain. Pausing or killing a session is
        remote work (a sidecar/engine round-trip each) done one session at a
        time, so N live sessions on a slow backend could otherwise hold the
        lifespan open past the container's stop_grace_period and earn a
        SIGKILL — which drains nothing at all. The lifespan passes what is
        left of the shared shutdown budget
        (``app.api.health_probes.drain_budget_s``); ``None`` (the default,
        and what tests use) means unbounded. Sessions not reached before the
        budget runs out are left to the process dying, i.e. exactly the
        pre-#2480 behaviour — a partial drain is strictly better than none,
        and both modes degrade sensibly: an unpaused pause-mode session still
        has its sandbox refs on the row (the next attach resumes from it),
        and an unkilled kill-mode sandbox is reclaimed by the successor's
        startup ``reap_orphan_sandboxes`` sweep.
        """
        # Armed BEFORE anything else, and before the first snapshot below:
        # from here on no caller may make a session live behind the drain
        # (see ChatShuttingDown).
        self._shutting_down = True

        # The deadline starts HERE, not after the reaper stops: cancelling the
        # reaper mid-sweep can itself wait on remote work (a destroy call), and
        # a bound that starts after it would not be the whole-drain bound this
        # method advertises.
        deadline = None if budget_s is None else time.monotonic() + max(budget_s, 0.0)

        def _remaining() -> float | None:
            return None if deadline is None else deadline - time.monotonic()

        await self._workspace_preparations.close(timeout=0)

        # Pre-warms go first, before any session is drained. They are
        # speculative work nobody is waiting on, so a drain must neither wait on
        # one nor let it keep running against a half-torn-down process — and
        # cancelling them up front frees whatever they hold for the real drain
        # that follows. Cancelled tasks settle immediately (the pre-warm body
        # catches `Exception`, not `BaseException`), so this costs the budget
        # nothing in practice; it is bounded anyway rather than trusted to.
        await self._cancel_prewarms(_remaining())
        pending_dispatch = [*self._pending_dispatch_tasks.values()]
        if self._pending_dispatch_poll is not None:
            pending_dispatch.append(self._pending_dispatch_poll)
        for task in pending_dispatch:
            task.cancel()
        if pending_dispatch:
            await asyncio.wait(
                pending_dispatch, timeout=None if _remaining() is None else max(_remaining() or 0.0, 0.0)
            )
        self._pending_dispatch_poll = None
        await self._durable.settle_pending_claims(_remaining())

        # Harvests next, and AWAITED rather than cancelled (Devin review round
        # 6): a harvest is mid-upload to the object store with its
        # `agent_artifacts` row not yet written, so killing it can leave bytes
        # with no row — and it reads the very sandboxes the loop below is
        # about to pause or kill. Bounded by the same drain budget: a harvest
        # that outlives it is cancelled, which is still better than holding
        # the lifespan open until SIGKILL drains nothing at all.
        await self._settle_harvests(_remaining())

        # The idle reaper pauses/kills sessions on its own 60s tick. Leaving
        # it running across the drain lets it mutate the very sessions this
        # loop is walking (and leaves a task pending when the loop closes),
        # so stop it first — nothing it does is wanted once the process is
        # going down. It is already cancelled by the time we wait on it, so a
        # timed-out wait simply moves on.
        idle_task = self._idle_task
        if idle_task is not None and not idle_task.done():
            idle_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await asyncio.wait_for(idle_task, timeout=_remaining())
        self._idle_task = None

        # Re-sweep rather than walk one snapshot: a caller already INSIDE
        # create_session/attach when the gate above was armed can still land
        # a live session a moment after the first snapshot is taken, and a
        # session nothing drains keeps its tasks and sandbox past the
        # lifespan's database close. Each chat_id is drained at most once, so
        # this terminates even if a drain leaves the entry in `_live`.
        try:
            await self._drain_live_sessions(deadline, _remaining)
        finally:
            if not await self._workspace_preparations.close(_remaining()):
                logger.warning("chat shutdown: workspace preparation remains owned until cleanup settles")
            while self._runner_installs:
                _done, pending = await asyncio.wait(
                    self._runner_installs, timeout=None if _remaining() is None else max(_remaining() or 0.0, 0.0)
                )
                if pending:
                    logger.warning(
                        "chat shutdown: %d runner install(s) remain owned until cleanup settles", len(pending)
                    )
                    break
            await self._durable.release_all(5.0 if _remaining() is None else max(min(_remaining() or 0.0, 5.0), 0.1))
            await self._settle_bound_outcomes(_remaining())
            await self._settle_audit_writes(_remaining())
            await self._card_facts.close(2.0 if _remaining() is None else min(_remaining() or 0.0, 2.0))

    async def _settle_audit_writes(self, remaining: float | None) -> None:
        writes = list(self._audit_writes)
        if not writes:
            return
        _done, pending = await asyncio.wait(writes, timeout=None if remaining is None else max(remaining, 0.0))
        if pending:
            logger.warning(
                "chat shutdown: %d tool-call audit write(s) not finished within the drain budget", len(pending)
            )

    async def _drain_live_sessions(self, deadline: float | None, _remaining: Callable[[], float | None]) -> None:
        handled: set[str] = set()
        while True:
            pending = [chat_id for chat_id in list(self._live.keys()) if chat_id not in handled]
            if not pending:
                # `_live` is drained — but an activation that passed the gate
                # a moment before it was armed is still invisible here:
                # attach()/send_user_message() hold the per-chat_id session
                # lock across their whole spawn tree, and _spawn_live
                # registers into `_live` only once the spawn RETURNS. Spend
                # whatever budget the real drain left waiting for it, then
                # look again.
                if deadline is not None and await self._await_inflight_activation(_remaining()):
                    continue
                return
            for chat_id in pending:
                handled.add(chat_id)
                live = self._live.get(chat_id)
                if live is None:
                    continue
                remaining = _remaining()
                if remaining is not None and remaining <= 0.0:
                    # `chat_id` is already in `handled` but was never
                    # attempted — report it as undrained, which it is.
                    self._log_drain_budget_exhausted(handled - {chat_id})
                    return
                try:
                    # timeout=None is an unbounded wait, which is what the
                    # no-budget default wants.
                    await asyncio.wait_for(self._drain_one_on_shutdown(live), timeout=remaining)
                except TimeoutError:
                    # `remaining` WAS the whole remaining budget, so there is
                    # none left for the sessions behind this one either. This
                    # one was cancelled mid-drain, so it counts as undrained.
                    self._log_drain_budget_exhausted(handled - {chat_id})
                    return

    async def _settle_harvests(self, remaining: float | None) -> None:
        """Stop scheduling harvests, then wait for whatever is still running.

        Called once, at the top of the drain. CLOSING comes first and covers
        every LIVE session, not merely the ones with a harvest in flight right
        now (Devin review round 8): the pump tasks keep running during the
        drain, so a session that was still answering when shutdown began would
        otherwise emit its `done`, pass the closed-set check, and start a
        harvest against a sandbox this drain is about to destroy.

        Then settle in a LOOP rather than one pass: a harvest already running
        can itself schedule a deferred re-run, and a session can leave `_live`
        mid-drain. The loop ends when nothing is left or the budget runs out,
        whichever comes first; anything still running past the bound is
        cancelled and logged, because holding the lifespan open until SIGKILL
        drains nothing at all.
        """
        self._harvest_rerun.clear()
        self._harvest_rerun_turn_ids.clear()
        self._harvest_closed.update(self._live.keys())
        self._harvest_closed.update(self._harvest_tasks.keys())

        deadline = None if remaining is None else time.monotonic() + max(remaining, 0.0)
        announced = False
        while True:
            self._harvest_rerun.clear()
            self._harvest_rerun_turn_ids.clear()
            tasks = [t for t in self._harvest_tasks.values() if not t.done()]
            if not tasks:
                return
            if not announced:
                logger.info("shutdown: waiting for %d in-flight artifact harvest(s)", len(tasks))
                announced = True
            left = None if deadline is None else deadline - time.monotonic()
            if left is not None and left <= 0.0:
                left = 0.0
            _done, pending = await asyncio.wait(tasks, timeout=left)
            if not pending:
                continue  # re-check: a finishing harvest may have queued a re-run
            for task in pending:
                task.cancel()
            logger.warning(
                "shutdown: %d artifact harvest(s) did not finish within the drain budget — cancelled",
                len(pending),
            )
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await asyncio.wait(pending, timeout=1.0)
            return

    async def _cancel_prewarms(self, remaining: float | None) -> None:
        """Cancel every in-flight pre-warm and wait for them to settle.

        Bounded by whatever is left of the drain budget: a pre-warm holds an
        HTTP client mid-request, and the point of cancelling is to close it on
        the way out rather than leave it to loop teardown. A task that somehow
        outlives its cancellation must not then hold the whole shutdown.
        """
        prewarms = list(self._prewarm_tasks)
        if not prewarms:
            return
        for task in prewarms:
            task.cancel()
        # `asyncio.wait`, not `wait_for(gather(...))`: on timeout `wait_for`
        # cancels what it is waiting on and then AWAITS that cancellation, so a
        # task that swallows `CancelledError` would hold the shutdown open
        # through the very bound meant to stop it. `wait` just returns what is
        # still pending and leaves it to the dying process.
        _done, pending = await asyncio.wait(prewarms, timeout=None if remaining is None else max(remaining, 0.0))
        if pending:
            logger.warning("chat shutdown: %d pre-warm(s) did not settle within the drain budget", len(pending))

    async def _await_inflight_activation(self, remaining: float | None) -> bool:
        """Wait for ONE in-flight session activation to settle.

        Returns True when something was waited on (the caller re-checks
        ``_live``), False when nothing is in flight or the budget is gone.
        The lock is released immediately — ``kill()`` takes the same
        per-chat_id lock, so holding one across the drain would deadlock.

        Deliberately runs only after the live sessions are drained: an
        in-flight docker spawn can take seconds, and spending the budget on
        it before the sessions that already exist would starve the drain of
        its primary job.
        """
        held = [(chat_id, lock) for chat_id, lock in list(self._session_locks.items()) if lock.locked()]
        if not held:
            return False
        if remaining is not None and remaining <= 0.0:
            logger.warning(
                "chat shutdown: %d session activation(s) still in flight with no drain budget left "
                "(%s); their sandboxes are left to the successor's startup orphan sweep",
                len(held),
                ", ".join(chat_id for chat_id, _ in held[:10]),
            )
            return False
        chat_id, lock = held[0]
        try:
            await asyncio.wait_for(lock.acquire(), timeout=remaining)
        except TimeoutError:
            logger.warning("chat shutdown: activation of %s did not settle within the drain budget", chat_id)
            return False
        lock.release()
        return True

    def _log_drain_budget_exhausted(self, handled: set[str]) -> None:
        undrained = [chat_id for chat_id in list(self._live.keys()) if chat_id not in handled]
        logger.warning(
            "chat shutdown drain budget exhausted — %d live session(s) left undrained (%s); "
            "raise AGNES_DRAIN_TIMEOUT_S (staying under the container's stop_grace_period) "
            "if this recurs",
            len(undrained),
            ", ".join(undrained[:10]) or "-",
        )

    async def _drain_one_on_shutdown(self, live: LiveSession) -> None:
        """Pause-or-kill one live session on shutdown — the per-session body
        of :meth:`shutdown`, split out so the budget can bound it."""
        chat_id = live.chat_id
        # The inbound consumer is deliberately NOT part of `live.tasks` (see
        # LiveSession.inbound_task) — it outlives a pause so a paused session
        # still wakes for a cross-gateway message, and it calls _resume_live
        # directly, so neither attach()'s nor send_user_message()'s gate sees
        # it. Left running it would un-pause a session this drain has just
        # parked, seconds before the databases close. Stop it first.
        await self._stop_inbound_consumer(live)
        if await self._durable.shutdown_recover(live):
            return
        if self._config.on_detach == "pause":
            async with self._get_session_lock(chat_id):
                await self._stop_inbound_consumer(live)
                if live.state == SessionState.PAUSED:
                    await self._release_routing_lease_on_shutdown(chat_id)
                    return
                if live.state == SessionState.ACTIVE:
                    try:
                        await self._pause_live(live, kill_on_failure=False, interrupt_reason="server_shutdown")
                        await self._release_routing_lease_on_shutdown(chat_id)
                        return
                    except Exception:
                        logger.exception("shutdown pause failed for %s — killing instead", chat_id)
        if live.turn_in_flight:
            try:
                await self._broadcast(
                    live,
                    {
                        "type": "error",
                        "kind": "server_restarting",
                        "message": "The chat server is restarting — please resend your last message.",
                    },
                )
                await self._broadcast(live, {"type": "done", "completion": COMPLETION_UNVERIFIED})
            except Exception:
                logger.exception("shutdown drain notice failed for %s", chat_id)
        try:
            await self.kill(chat_id, reason="server_shutdown")
        except Exception:
            logger.exception("error killing session %s on shutdown", chat_id)

    async def _stop_inbound_consumer(self, live: LiveSession) -> None:
        if live.inbound_task is not None and not live.inbound_task.done():
            live.inbound_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await live.inbound_task

    async def _release_routing_lease_on_shutdown(self, chat_id: str) -> None:
        try:
            await self._release_routing_lease(chat_id)
        except Exception:
            logger.warning("shutdown: routing lease release failed for %s", chat_id, exc_info=True)

    # --- attach + runtime methods (Task 5.2 / Task 8) -----------------------

    def _get_session_lock(self, chat_id: str) -> asyncio.Lock:
        """Return (creating on first use) the single per-chat_id lock that
        serializes attach()'s whole decision tree — see the docstring on
        ``self._session_locks`` in ``__init__`` for the double-spawn bug
        this closes, and for why the registry is bounded via LRU eviction
        rather than removed eagerly on kill()."""
        lock = self._session_locks.get(chat_id)
        if lock is None:
            lock = asyncio.Lock()
            self._session_locks[chat_id] = lock
        else:
            self._session_locks.move_to_end(chat_id)
        if len(self._session_locks) > _SESSION_LOCKS_MAX_ENTRIES:
            self._evict_stale_session_locks()
        return lock

    def _evict_stale_session_locks(self) -> None:
        """Trim ``self._session_locks`` back toward
        ``_SESSION_LOCKS_MAX_ENTRIES`` once it grows past the cap.

        Walks the map in LRU order (oldest-accessed first, per
        ``OrderedDict`` + the ``move_to_end`` call in
        ``_get_session_lock``) and drops entries whose lock is currently
        unlocked, stopping as soon as the map is back under the cap. Any
        entry that is ``.locked()`` is skipped and left for a later sweep
        — see ``self._session_locks``'s docstring in ``__init__`` for why
        eviction never touches a lock that looks (even momentarily) held.
        """
        target = _SESSION_LOCKS_MAX_ENTRIES
        for chat_id in list(self._session_locks.keys()):
            if len(self._session_locks) <= target:
                return
            lock = self._session_locks.get(chat_id)
            if lock is not None and not lock.locked():
                del self._session_locks[chat_id]

    def _get_cap_lock(self, user_email: str) -> asyncio.Lock:
        """Return (creating on first use) the per-user lock that serializes
        ``_enforce_concurrency_cap_on_resume``'s check-then-reserve step —
        see ``self._cap_locks``'s docstring in ``__init__``. Same bounded-LRU
        shape as ``_get_session_lock``, keyed by user_email instead of
        chat_id."""
        lock = self._cap_locks.get(user_email)
        if lock is None:
            lock = asyncio.Lock()
            self._cap_locks[user_email] = lock
        else:
            self._cap_locks.move_to_end(user_email)
        if len(self._cap_locks) > _CAP_LOCKS_MAX_ENTRIES:
            self._evict_stale_cap_locks()
        return lock

    def _evict_stale_cap_locks(self) -> None:
        """Trim ``self._cap_locks`` back toward ``_CAP_LOCKS_MAX_ENTRIES`` —
        same LRU-oldest-unlocked-first sweep as ``_evict_stale_session_locks``."""
        target = _CAP_LOCKS_MAX_ENTRIES
        for user_email in list(self._cap_locks.keys()):
            if len(self._cap_locks) <= target:
                return
            lock = self._cap_locks.get(user_email)
            if lock is not None and not lock.locked():
                del self._cap_locks[user_email]

    def _release_resume_reservation(self, chat_id: str) -> None:
        """Release a reservation ``_enforce_concurrency_cap_on_resume`` placed
        on ``chat_id`` — called by every caller of that method once the
        resumed turn's fate (delivered or refused before it started) is
        known. A plain ``set.discard`` needs no lock: by the time this runs,
        the reservation has already done its job (closing the window between
        the cap check and the turn actually starting), and removing it a
        moment early or late changes nothing a concurrent check would see
        differently, since ``session_counts_toward_cap`` counts the turn
        directly once it is genuinely running."""
        self._resuming_chat_ids.discard(chat_id)

    async def attach(self, chat_id: str, ws, *, is_primary: bool = True) -> None:
        """Ensure the session is running and seat ws as a sink.

        Decision tree (Task 8, extended by wave-2F task 5):
        1. Live ACTIVE  → cancel any linger task, seat sink.
        2. Live PAUSED  → resume provider, restart tasks, seat sink.
        3. No live entry, but another gateway's routing lease owns this
           chat_id → cross-gateway claim-then-respawn takeover
           (_takeover_foreign_session).
        4. No live entry but repo row has sandbox refs → _resume_from_row (post-restart).
        5. Otherwise    → _spawn_live (today's spawn body).

        Critical-1 fix: the ENTIRE tree above — including the takeover /
        resume-from-row / spawn calls, not just the initial branch check —
        now runs under ``self._get_session_lock(chat_id)``, a single lock
        per chat_id. Previously only ``_takeover_foreign_session`` had its
        own (narrower) lock, and it released its *decision* section (by
        registering a state=NEW LiveSession into ``self._live``) before its
        ``_respawn_fresh`` spawn actually finished — a second attach() call
        for the same chat_id landing on this gateway in that window would
        see a non-None ``self._live[chat_id]`` (state NEW, not ACTIVE/
        PAUSED), see ``owner_of`` now resolving to THIS gateway (the first
        call's claim already landed), see no sandbox_id on the repo row
        (already cleared before the fresh spawn), and fall all the way
        through to ``_spawn_live`` — a second, independent spawn that
        clobbered ``self._live[chat_id]`` and leaked the first spawn's
        sandbox/tasks. Locking the whole method means a second concurrent
        attach() for the same chat_id simply waits for the first to fully
        settle (ACTIVE, PAUSED, or a clean failure) before it ever reads
        ``self._live`` — it can never observe a mid-flight stub.

        attach() is now fast only in the already-live case: it returns after
        seating the sink. The pump/wait tasks run independently — attach no
        longer awaits them. The caller is responsible for keeping ws reading
        until it wants to disconnect, then calling detach_sink().

        The decision tree itself lives in ``_ensure_live_locked`` — shared
        with ``add_sink(..., ensure_live=True)``.
        """
        async with self._get_session_lock(chat_id):
            if not isinstance(ws, ChannelBufferSink) and await self._is_channel_seat_session(chat_id):
                raise ChannelSeatRefused("channel_seat_not_attachable")
            live = await self._ensure_live_locked(chat_id)
            await self._seat_sink(live, ws, is_primary=is_primary)

    async def _ensure_live_locked(self, chat_id: str) -> LiveSession:
        try:
            return await self._make_live_locked(chat_id)
        except Exception as exc:
            self._note_chat_start_failure(chat_id, exc)
            raise

    def _note_chat_start_failure(self, chat_id: str, exc: Exception) -> None:
        if getattr(exc, "_chat_start_failure_noted", False) or _is_expected_start_refusal(exc):
            return
        with contextlib.suppress(AttributeError):
            exc._chat_start_failure_noted = True  # type: ignore[attr-defined]
        error_type = type(exc).__name__
        cause_type = type(exc.__cause__).__name__ if exc.__cause__ is not None else None
        logger.error(
            "chat_start_failed chat_id=%s error_type=%s cause_type=%s error=%s",
            chat_id,
            error_type,
            cause_type,
            " ".join(str(exc).split())[:300],
            extra={
                "event": "chat_start_failed",
                "chat_id": chat_id,
                "error_type": error_type,
                "cause_type": cause_type,
            },
        )

    async def _make_live_locked(self, chat_id: str) -> LiveSession:
        """Return a usable, running ``LiveSession`` for ``chat_id`` —
        resuming, taking over, or spawning one if none exists yet.

        Caller MUST already hold ``self._get_session_lock(chat_id)`` — see
        ``attach()``'s docstring (Critical-1 fix) for why the ENTIRE
        decision tree below, not just the branch check, must be serialized
        per chat_id: a second caller reading ``self._live``/``routing.owner_of``
        mid-decision could see a half-settled stub and independently spawn a
        second runner for the same session.

        Decision tree (Task 8, extended by wave-2F task 5):
        1. Live ACTIVE  → cancel any linger task, return it.
        2. Live PAUSED  → resume provider, restart tasks, return it.
        3. No live entry, but another gateway's routing lease owns this
           chat_id → cross-gateway claim-then-respawn takeover
           (_takeover_foreign_session).
        4. No live entry but repo row has sandbox refs → _resume_from_row (post-restart).
        5. Otherwise    → _spawn_live (today's spawn body).

        Inside the lock, so a caller that wins the lock just as the drain
        arms the gate still sees it: every branch below either spawns/
        resumes a sandbox or hands back one the drain is about to tear
        down. Shared by both callers that can make a session live —
        ``attach()`` and ``add_sink(..., ensure_live=True)``.
        """
        self._refuse_if_shutting_down("attach to a session")

        live = self._live.get(chat_id)
        await self._refuse_if_computers_off(chat_id, live)
        if live is not None and _turn_gated(live) and live.state != SessionState.DEAD:
            # A reconnect to a live companion re-checks the binding (B6):
            # revoked access, a moved pin or a flipped switch must not be
            # bridged by a socket that simply reattaches.
            await self._assert_companion_ok(self._repo.get_session(chat_id), stage="attach")
        if (
            live is not None
            and live.state in (SessionState.ACTIVE, SessionState.PAUSED)
            and not await self._durable.still_owner(live)
        ):
            live.fenced = True
            await self._fence_lost_ownership(chat_id, live)
            live = None
        if live is not None and live.state == SessionState.ACTIVE:
            if live.expected_runner_protocol == 5:
                raise SessionRuntimeUnavailable("Historical Copilot gateway execution requires verified retirement")
            self._cancel_linger(live)
            return live
        if live is not None and live.state == SessionState.PAUSED:
            await self._resume_live(live)
            return live
        if live is not None:
            # A stub LiveSession (state NEW/DEAD) left behind by a PRIOR
            # call that was interrupted before it could settle (e.g. a
            # takeover/spawn that raised mid-flight). Since this whole
            # method now serializes on one lock per chat_id, no other
            # concurrent attach() could have produced this — it can only
            # be a genuinely abandoned entry from an earlier failure.
            # Drop it and fall through to decide afresh below rather
            # than seating a sink on a session with no usable handle.
            self._live.pop(chat_id, None)
            self._drop_run_dispatch(chat_id)
        # wave-2F task 5: no LiveSession here. Before touching the repo row's
        # sandbox refs (which _resume_from_row would try to *reconnect* via
        # provider.resume() — unsafe for a runner this process never itself
        # pushed a broker ticket to, see _takeover_foreign_session's
        # docstring), find out whether a DIFFERENT gateway currently owns
        # this session's routing lease. `owner is None` (unclaimed/expired)
        # or `owner == this_gw` (stale self-claim, e.g. a lease that outlived
        # a local kill()) both fall through to the existing
        # resume-from-row/spawn story below, unchanged. Under the default
        # `memory` backend `owner` can never differ from `this_gw` (single
        # process — see app.chat.routing's module docstring), so this branch
        # is simply never taken there.
        await self._durable.prepare(chat_id)
        this_gw = routing.this_gateway_id()
        owner = await asyncio.to_thread(routing.owner_of, chat_id)
        if owner is not None and owner != this_gw:
            return await self._takeover_foreign_session(chat_id, owner)
        session = self._repo.get_session(chat_id)
        if session is None:
            raise SessionNotFound(chat_id)
        if session.sandbox_id is not None and session.runner_pid is not None:
            if session.sandbox_id.startswith(_COMPUTER_SANDBOX_PREFIX) and not await asyncio.to_thread(
                routing.claim_session, chat_id, this_gw, ttl_s=_ROUTING_LEASE_TTL_SEC
            ):
                owner = await asyncio.to_thread(routing.owner_of, chat_id)
                if owner is not None and owner != this_gw:
                    return await self._takeover_foreign_session(chat_id, owner)
            live = await self._resume_from_row(session)
            if live is not None:
                return live
            # resume failed → refs cleared by _resume_from_row, fall through
            session = self._repo.get_session(chat_id)
            if session is None:
                raise SessionNotFound(chat_id)
        return await self._spawn_live(session)

    async def _seat_sink(self, live: LiveSession, ws, *, is_primary: bool) -> None:
        """Replay the in-progress turn buffer to ws, append to sinks, send ready.

        Deliberately does NOT replay persisted history: the web client loads
        it via GET /sessions/{id}/messages before opening the WS (replaying
        here would render every message twice), and the Slack bridge must not
        re-post old messages into the channel. Full history replay lives only
        in add_sink() for late joiners that have no REST history-load step.
        The turn buffer IS replayed — a mid-turn reconnect picks up exactly
        the frames the runner already emitted (snapshot to avoid racing the
        pump task).

        ``ws`` may be a raw sink or an ``app.chat.replay.GapReplayGate``
        wrapper (2026-07-18 reconnect-race fix): ``app.api.chat``'s
        ws_stream/ws_join routes seat a gate here BEFORE computing the
        gap replay precisely so that a frame broadcast between this call
        and the gap-replay send lands in the gate's buffer instead of
        being silently lost — see that module and ``GapReplayGate`` for
        the full mechanism. Either way this method only ever calls
        ``send_json``/relies on duck typing, so it's unaffected either
        way."""
        # Unanswered approval cards replay alongside the turn buffer: they
        # are separate state precisely because they outlive the turn, so
        # they must be re-sent explicitly rather than ridden along.
        if await self._restore_parked_approvals(live, announce=False):
            self._publish_status(live)
        await self._replay_pending_approvals_to(live, ws)
        for frame in list(live.turn_buffer):
            await ws.send_json(frame)
        if live.live_activity is not None:
            await ws.send_json(live.live_activity)
        if is_primary:
            live.sinks.insert(0, SinkEntry(participant_email=live.user_email, sink=ws))
        else:
            live.sinks.append(SinkEntry(participant_email=live.user_email, sink=ws))
        await self._push.sync_presence(live)
        # Sent directly to this one sink (not _broadcast — every other sink
        # already has its own connection, no fan-out needed here), so it
        # needs its own stamp (wave-2F task 2).
        #
        # `turn_in_flight` (#1973) is the authoritative answer to "is an answer
        # being written right now", from the process that hosts the runner. The
        # ticket response carries the same flag so the client can paint the
        # working state before the socket exists; this is what lets it CORRECT
        # that guess — a turn that finished in between (or a ticket minted by a
        # replica with no manager, which always reports False) is reconciled
        # here instead of leaving a spinner nothing will ever clear.
        await ws.send_json(
            stamp_frame(live.chat_id, {"type": "ready", "turn_in_flight": live.turn_in_flight, "heartbeat": True})
        )
        await self._send_runtime_ready_snapshot(live, ws)
        await self._replay_admin_state_to(live, ws, live.user_email)

    def _has_current_runtime_confirmation(
        self, live: LiveSession, confirmation: tuple[SandboxHandle, int, int | None, int, str | None]
    ) -> bool:
        handle, generation, owner_generation, _, _ = confirmation
        return bool(
            not getattr(self, "_shutting_down", False)
            and self._live.get(live.chat_id) is live
            and live.state == SessionState.ACTIVE
            and not live.fenced
            and not live.quiescing
            and not live.cancel_event.is_set()
            and live.handle is handle
            and live.runner_generation == generation
            and live.owner_generation == owner_generation
            and live.confirmed_runtime is confirmation
            and live.current_pump is not None
            and not live.current_pump.done()
            and live.current_wait is not None
            and not live.current_wait.done()
        )

    async def _send_runtime_ready_snapshot(self, live: LiveSession, sink) -> None:
        from app.chat.copilot_policy import FAST_CONVERSATION_PROTOCOL_VERSION, selected_copilot

        if not selected_copilot(self._config):
            return
        confirmation = live.confirmed_runtime
        if confirmation is None or not self._has_current_runtime_confirmation(live, confirmation):
            return
        handle, _, owner_generation, version, _ = confirmation
        if owner_generation is None:
            return
        try:
            if version in (FAST_CONVERSATION_PROTOCOL_VERSION, 5):
                await self._copilot_live_policy(live, require_confirmed=True)
            row, owner = await asyncio.gather(
                asyncio.to_thread(self._repo.get_session, live.chat_id),
                asyncio.to_thread(chat_turns_repo().get_owner, live.chat_id),
            )
        except Exception:
            logger.warning("Current runtime readiness unavailable for %s", live.chat_id, exc_info=True)
            return
        async with live.runner_protocol_lock:
            if (
                not self._has_current_runtime_confirmation(live, confirmation)
                or row is None
                or (row.sandbox_id, row.runner_pid) != (handle.sandbox_id, handle.pid)
                or row.relay_protocol_version != version
                or owner is None
                or owner.get("owner_gateway") != routing.this_gateway_id()
                or owner.get("generation") != owner_generation
                or owner.get("lease_live") is not True
                or owner.get("quiesce_generation") is not None
                or (version in (FAST_CONVERSATION_PROTOCOL_VERSION, 5) and not live.fixed_credentials_ready.is_set())
            ):
                return
            frame = stamp_frame(live.chat_id, {"type": "runner_ready"})
        async with asyncio.timeout(5):
            await sink.send_json(frame)

    def _load_agent_row(self, agent_id: str | None, session: Any = None) -> dict | None:
        """Best-effort load of an `agents` row for spawn-time profile
        resolution (Task 7). Returns ``None`` on a missing id, a missing
        row, or any repo error — a lookup failure must never block a chat
        spawn; it just means the session falls back to today's static
        profile behavior and no scope snapshot is recorded."""
        if not agent_id:
            return None
        from src.workflows.agent_claims import assert_session_may_use_agent

        assert_session_may_use_agent(session)
        try:
            from src.repositories import agents_repo

            return agents_repo().get_by_id(agent_id, include_managed=True)
        except Exception:
            logger.exception("agent row lookup failed for agent_id=%s — spawn continues without it", agent_id)
            return None

    def _narrow_session_memory_rules(self, session: ChatSession, agent_row: dict, session_dir: Path) -> Any:
        """Re-materialize `.claude/rules/km_*.md` for a session whose identity
        narrows its caller's — a scoped agent.

        The workspace-level convergence (``WorkdirManager._reconcile_corporate_
        memory``) writes the SESSION USER's corporate memory, which every plain
        session of theirs links and reads with the user's own authority. That
        is right for them and wrong for a scoped agent: the rules file is
        delivered content, so an agent scoped to one memory domain that starts
        its turn holding every rule its caller can reach has already been given
        the text its scope exists to withhold, whatever the tool seams enforce
        afterwards. (Devin Review on #2552.)

        A passthrough agent running for its own owner is not narrowed and is
        left alone — its authority IS the caller's, so the workspace set is
        already the right answer and copying `.claude` per session would buy
        nothing.

        FAIL-CLOSED, and this is the one place in the corporate-memory path
        where that beats "keep what is on disk": a render that fails for a
        NARROWED session leaves the caller-wide set sitting in the sandbox, so
        the failure is answered with an empty set instead. The user's own
        workspace copy is untouched either way.

        Never raises into spawn — a failure here costs this session its
        corporate memory, never the session.
        """
        try:
            from app.chat.memory_rules import decisions_payload
            from app.chat.session_identity import content_principal, narrows_the_caller
            from app.chat.session_memory import organisation_rule_files, select_session_memory
            from src.repositories import users_repo

            owner = users_repo().get_by_email(session.user_email)
            if owner is None:
                return None
            owner = dict(owner)
            principal = content_principal(session, owner)
            if not narrows_the_caller(principal, owner):
                return None
            files = None
            if principal:
                selection = select_session_memory(session, owner)
                files = organisation_rule_files(
                    selection,
                    decisions_payload(selection.subject, session.user_email, getattr(session, "started_at", None)),
                )
            self._workdir_mgr.override_session_memory_rules(session_dir, session.user_email, files or {})
            return principal if files is not None else _RULES_WITHHELD
        except Exception:
            logger.exception(
                "narrowed corporate-memory materialization failed for session=%s — spawn continues",
                session.id,
            )
            try:
                self._workdir_mgr.override_session_memory_rules(session_dir, session.user_email, {})
            except Exception:
                logger.exception("could not withhold corporate memory from session=%s", session.id)
        return _RULES_WITHHELD

    # --- artifact-companion: fail-closed lifecycle (Ask Agnes phase 2, B5-B7)

    def _audit_companion_denied(self, session: Any, reason: str, *, stage: str) -> None:
        """One ``chat.companion_denied`` row per refusal — identifiers and
        the reason, never content (no message text, no artifact title)."""
        user_email = getattr(session, "user_email", None)
        log_safe(
            user_id=_user_id_or_email(user_email),
            action="chat.companion_denied",
            resource=f"session:{getattr(session, 'id', '?')}",
            params={"reason": reason, "stage": stage},
        )

    def _resolve_companion_or_refuse(self, session: ChatSession, *, stage: str):
        """The companion's freshly validated profile + resolution, or a
        :class:`CompanionRefused` (audited) — what every spawn and respawn
        materializes from. Synchronous repository reads, like the profile
        resolution beside it in ``_spawn_live``."""
        from app.chat.artifact_chat import resolve_bound_session

        try:
            return resolve_bound_session(session)
        except CompanionRefused as refused:
            self._audit_companion_denied(session, refused.reason, stage=stage)
            raise

    async def _assert_companion_ok(self, session: ChatSession | None, *, stage: str) -> CompanionResolution | None:
        """Validate a companion session before a resume or reconnect —
        ``None`` for any other session. Raises :class:`CompanionRefused`
        (audited): a reconnect/resume of a companion whose binding no longer
        holds is refused rather than handed a runner (B6)."""
        if is_designer_session(session):
            try:
                await asyncio.to_thread(check_designer_session, session)
            except CompanionRefused as refused:
                self._audit_companion_denied(session, refused.reason, stage=stage)
                raise
            return None
        if not is_artifact_bound(session):
            return None
        try:
            return await asyncio.to_thread(validate_companion_session, session)
        except CompanionRefused as refused:
            self._audit_companion_denied(session, refused.reason, stage=stage)
            raise

    def _action_resume_rejected(self, session: ChatSession) -> bool:
        if not is_action_mode_session(session):
            return False
        require_enforcing_provider(self._runtime_for_session(session).provider)
        validate_action_session(session)
        return self._workdir_mgr.existing_action_session_dir(session.id) is None

    def _prepare_action_session_dir(self, session: ChatSession, *, reuse: bool = False) -> Path:
        require_enforcing_provider(self._runtime_for_session(session).provider)
        validate_action_session(session)
        if reuse or self._preserve_runtime_workspace(session):
            existing = self._workdir_mgr.existing_action_session_dir(session.id)
            if existing is not None:
                return existing
            from app.chat.runtime_workspace import workspace_dir

            root = workspace_dir(session)
            if root.exists() or root.is_symlink():
                raise SessionRuntimeUnavailable("Existing action workspace requires repair before it can be resumed")
        return self._workdir_mgr.prepare_action_session_dir(session.id, self._action_claude_md(session))

    def _action_claude_md(self, session: ChatSession) -> str:
        from src.voice.instructions import resolve_agent_instructions
        from src.workflows.agent_claims import claim_from_session

        step_claim = claim_from_session(session)
        if step_claim is not None:
            text = (step_claim.instructions or "").strip()
        else:
            agent_row = self._load_agent_row(session.agent_id, session)
            text = resolve_agent_instructions(agent_row).text.strip() if agent_row else ""
        if not text:
            return ACTION_MODE_CLAUDE_MD
        return f"{ACTION_MODE_CLAUDE_MD}\n# Agent instructions\n\n{text}\n"

    async def _prepare_companion_respawn(self, session: ChatSession, live: LiveSession, *, stage: str) -> Path | None:
        """Before ANY ``_spawn_runner`` that reuses an existing session
        directory (``_respawn_fresh``, the crash loop, the pin-change
        respawn): re-validate the companion and re-materialize its CURRENT
        persona into that directory, so a respawned runner never boots on a
        stale ``CLAUDE.md``. Returns the session directory, or ``None`` for
        a non-companion session (nothing to do). Raises
        :class:`CompanionRefused` (audited) — the caller decides whether that
        ends recovery or propagates."""
        if is_action_mode_session(session):
            prepared_session = copy.deepcopy(session)
            session_dir = await self._run_workspace_preparation(
                session, lambda: self._prepare_action_session_dir(prepared_session), threaded=True
            )
            live.session_dir = session_dir
            return session_dir
        if is_designer_session(session):
            try:
                prepared_session = copy.deepcopy(session)
                designer_prof = await self._run_workspace_preparation(
                    session, lambda: resolve_designer_session(prepared_session), threaded=True
                )
            except CompanionRefused as refused:
                self._audit_companion_denied(session, refused.reason, stage=stage)
                raise
            prepared_session = copy.deepcopy(session)
            session_dir = await self._run_workspace_preparation(
                session, lambda: self._prepare_user_session_dir(prepared_session, designer_prof)
            )
            live.session_dir = session_dir
            return session_dir
        if not is_artifact_bound(session):
            return None
        prepared_session = copy.deepcopy(session)
        prof, resolution = await self._run_workspace_preparation(
            session, lambda: self._resolve_companion_or_refuse(prepared_session, stage=stage), threaded=True
        )
        prepared_session = copy.deepcopy(session)
        session_dir = await self._run_workspace_preparation(
            session, lambda: self._prepare_user_session_dir(prepared_session, prof)
        )
        live.session_dir = session_dir
        live.companion_fingerprint = resolution.pin_fingerprint
        return session_dir

    async def _enforce_companion_turn(self, live: LiveSession, sender: str | None) -> None:
        """The delivery-boundary gate (B5b) + pin freshness (B7), run by
        ``_deliver_local_user_message`` for a companion right before the
        ``user_msg`` write — after any refresh/respawn the turn triggered
        and regardless of which path delivered it (direct send, queued
        forward, crash redelivery). A refusal raises
        :class:`CompanionTurnRefused` after telling the sender's own sinks;
        the row (if any) stays persisted and is reported as undelivered.

        When the pinned agent's instructions changed since this runner was
        spawned, the runner is replaced first — same artifact, same version,
        same pin id, fresh persona — and THIS turn reaches the new one.
        """
        if not _turn_gated(live):
            return
        resolution = await self._companion_gate(live.chat_id, sender or live.user_email, live, stage="delivery")
        if resolution is None:
            return
        if live.companion_fingerprint is None:
            live.companion_fingerprint = resolution.pin_fingerprint
            return
        if resolution.pin_fingerprint == live.companion_fingerprint:
            return
        logger.info("companion %s: the pinned agent's instructions changed; respawning before this turn", live.chat_id)
        await self._respawn_companion_for_pin_change(live)

    async def _respawn_companion_for_pin_change(self, live: LiveSession) -> None:
        """Kill and replace a companion's runner with one materialized on
        the pin's CURRENT instructions (B7). Reuses the exec-profile respawn
        (``_respawn_native_runner_for_profile_change``) after the session
        directory was re-materialized, so both providers get the same
        kill-then-spawn: the native runner reads the new ``CLAUDE.md`` from
        the directory; the kai-agent engine renders the current pin into the
        workspace tarball it fetches for a fresh SDK process."""
        session = self._repo.get_session(live.chat_id)
        if session is None or live.session_dir is None:
            return
        await self._prepare_companion_respawn(session, live, stage="respawn")
        await self._respawn_native_runner_for_profile_change(live)

    async def _companion_gate(
        self, chat_id: str, sender: str, live: LiveSession | None, *, stage: str
    ) -> CompanionResolution:
        """``enforce_profile_access`` with the sender's own sinks notified —
        the same shape as ``_enforce_sender_limits``."""
        on_limit = None
        if live is not None:

            async def _notify(frame: dict) -> None:
                for entry in [e for e in list(live.sinks) if e.participant_email == sender]:
                    try:
                        await entry.sink.send_json(frame)
                    except Exception:
                        logger.warning("companion refusal notice: sink send failed for %s", chat_id)

            on_limit = _notify
        resolution = await enforce_profile_access(self._repo, chat_id, sender, on_limit=on_limit, stage=stage)
        if live is not None and resolution is not None and self._companion_persona_stale_on_engine(live, resolution):
            # The kai-agent engine keeps its own SDK process: killing the local
            # handle restarts nothing upstream, and the workspace tarball (which
            # renders the CURRENT pin) is read only by a fresh process — there
            # is no engine call that forces one. So a moved pin fingerprint is
            # a typed refusal on that provider, never a "refreshed" runner still
            # carrying the old instructions; the reader starts a new
            # conversation, which spawns fresh. The native providers respawn
            # instead (`_enforce_companion_turn`).
            reason = "companion_persona_changed"
            self._audit_companion_denied(self._repo.get_session(chat_id), reason, stage=stage)
            if on_limit is not None:
                await on_limit(companion_refusal_frame(reason))
            raise CompanionTurnRefused(reason)
        return resolution

    def _companion_persona_stale_on_engine(self, live: LiveSession, resolution: CompanionResolution) -> bool:
        """Whether the pin's instructions moved since the session was CREATED
        AND the provider cannot be given a fresh persona
        (``provides_own_credentials`` — the embedded kai-agent engine).

        Compared against the fingerprint STORED in the binding at creation,
        not ``live.companion_fingerprint``: on this provider a persona is
        never refreshed, so "as of creation" is exactly what the engine's
        process runs on — and a post-restart resume, which cannot know that
        and leaves the live value at ``""``, must not read as an edit that
        refuses every pinned companion for good. The native providers keep
        their live-fingerprint respawn (``_enforce_companion_turn``)."""
        if not _artifact_bound(live):
            return False
        if self._is_kai_session(live) is not True:
            return False
        return resolution.pin_fingerprint != (resolution.binding.pin_fingerprint or "")

    def _last_turn_marker(self, chat_id: str) -> str | None:
        """Non-``None`` iff ``chat_id`` has ever persisted a message.

        ``_spawn_live``/``_resume_from_row`` construct a brand-new
        ``LiveSession`` with no way to know whether the conversation they are
        (re)starting ever had a turn — the in-memory object is new either
        way. ``session_counts_toward_cap`` reads ``live.turn_id is None`` as
        "never turned, so it must still count toward the cap" (a freshly
        opened, unanswered tab must not slip the cap for free); without this,
        that same "never turned" reading also matched a RECONNECTED session
        with real history — a crash respawn or a post-restart resume — which
        made a genuinely idle, already-answered conversation wrongly keep
        holding its cap slot forever (Devin review on #2862: "Reopened
        conversations reclaim cap slots").

        Returns the last message's ``turn_id`` when there is one, else the
        message's own id as a non-``None`` stand-in — a legacy row written
        before the ``turn_id`` column existed, or any row on the frozen
        DuckDB backend (which drops the column on write, A3), carries
        ``turn_id=None`` despite being real history."""
        msgs = self._repo.list_recent_messages(chat_id, limit=1)
        if not msgs:
            return None
        return msgs[0].turn_id or msgs[0].id

    async def _run_workspace_preparation(
        self,
        session: ChatSession,
        operation: Callable[[], Any],
        *,
        threaded: bool = False,
        measure_startup: bool = False,
    ) -> Any:
        self._refuse_if_shutting_down("prepare a workspace")
        guarded = bool(
            early_admission.enabled(self._config)
            and self._current_runtime() == "docker"
            and getattr(self._config, "harness", "claude-code") == "copilot"
            and self._is_kai_session(session) is not True
        )
        generation = self._durable._owned.get(session.id) if guarded else None
        chat_id = session.id

        def prepare() -> Any:
            if measure_startup:
                early_admission.mark_startup("workspace_worker_begin")
            result = operation()
            if measure_startup:
                early_admission.mark_startup("workspace_worker_done")
            if generation is not None:
                owner = chat_turns_repo().get_owner(chat_id)
                if (
                    owner is None
                    or owner.get("owner_gateway") != routing.this_gateway_id()
                    or owner.get("generation") != generation
                    or owner.get("lease_live") is not True
                    or owner.get("quiesce_generation") is not None
                ):
                    raise ChatOwnedElsewhere(chat_id)
            return result

        if measure_startup:
            early_admission.mark_startup("workspace_worker_queued")
        result = await self._workspace_preparations.run(session.user_email, prepare, offload=threaded or guarded)
        if measure_startup:
            early_admission.mark_startup("workspace_worker_returned")
        self._refuse_if_shutting_down("prepare a workspace")
        return result

    def _prepare_single_user_workspace(
        self,
        session: ChatSession,
        agent_row: dict | None,
        slug: str | None,
        context: str | None,
        draft: dict | None,
    ) -> tuple[Path, CompanionResolution | None]:
        from app.chat.copilot_policy import copilot_enabled

        session_path = self._workdir_mgr.user_sessions_root(session.user_email) / session.id
        skip_personal_marketplace = bool(
            session.surface == Surface.WEB
            and not is_action_mode_session(session)
            and not getattr(session, "channel_thread_id", None)
            and session.sandbox_id is None
            and not session_path.exists()
            and not session_path.is_symlink()
            and early_admission.enabled(self._config)
            and copilot_enabled(self._config)
            and getattr(self._config, "provider", "") == "docker"
            and self._current_runtime() == "docker"
            and getattr(self._config, "harness", "claude-code") == "copilot"
            and self._workdir_mgr._native_session_context is True
            and self._workdir_mgr._export_marketplace is not None
        )
        if skip_personal_marketplace:
            stored_session = self._workdir_mgr._repo.get_session(session.id)
            skip_personal_marketplace = bool(
                stored_session is not None
                and stored_session.user_email == session.user_email
                and stored_session.agent_id == session.agent_id
                and stored_session.surface == Surface.WEB
                and stored_session.sandbox_id is None
            )
        early_admission.mark_startup("ensure_user_workdir_begin")
        if skip_personal_marketplace:
            self._workdir_mgr.ensure_user_workdir(session.user_email, reconcile_marketplace=False)
        else:
            self._workdir_mgr.ensure_user_workdir(session.user_email)
        early_admission.mark_startup("ensure_user_workdir_done")
        companion = None
        if is_artifact_bound(session) or slug == ARTIFACT_COMPANION_SLUG:
            prof, companion = self._resolve_companion_or_refuse(session, stage="spawn")
        else:
            early_admission.mark_startup("resolve_persona_begin")
            prof = self._resolve_native_persona(
                session, agent_row, profile_slug=slug, profile_context=context, resolved_inputs=True
            )
            early_admission.mark_startup("resolve_persona_done")
        claude_md_override = None
        from src.source_access.channel_reach import is_channel_session

        if (agent_row or is_channel_session(session)) and prof is None:
            claude_md_override = self._workdir_mgr.agent_workspace_prompt_override(session, agent_row)
        previously_profiled = prof is None and bool(getattr(session, "profile", None))
        early_admission.mark_startup("prepare_session_dir_begin")
        session_dir = self._workdir_mgr.prepare_session_dir(
            session.user_email,
            session.id,
            profile=prof,
            previously_profiled=previously_profiled,
            claude_md_override=claude_md_override,
        )
        early_admission.mark_startup("prepare_session_dir_done")
        if draft:
            try:
                self._workdir_mgr.materialize_preview_skill(
                    session_dir, session.user_email, draft.get("name", ""), draft.get("body", "")
                )
            except Exception:
                logger.exception("preview skill materialization failed for session=%s", session.id)
        return session_dir, companion

    def _prepare_user_session_dir(
        self,
        session: ChatSession,
        profile: ChatProfile | None = None,
        agent_row: dict | None = None,
        *,
        ensure: bool = False,
        check_previous_profile: bool = False,
    ) -> Path:
        if ensure:
            self._workdir_mgr.ensure_user_workdir(session.user_email)
        override = None
        if agent_row and profile is None:
            override = self._workdir_mgr.agent_workspace_prompt_override(session, agent_row)
        return self._workdir_mgr.prepare_session_dir(
            session.user_email,
            session.id,
            profile=profile,
            previously_profiled=check_previous_profile and profile is None and bool(getattr(session, "profile", None)),
            claude_md_override=override,
        )

    def _prepare_resume_persona(
        self, session: ChatSession, slug: str | None, context: str | None
    ) -> tuple[ChatProfile | None, dict | None]:
        if is_artifact_bound(session):
            profile, _resolution = self._resolve_companion_or_refuse(session, stage="resume")
            return profile, None
        if is_designer_session(session):
            try:
                return resolve_designer_session(session), None
            except CompanionRefused as refused:
                self._audit_companion_denied(session, refused.reason, stage="resume")
                raise
        if not is_action_mode_session(session) and self._is_kai_session(session) is not True:
            agent_row = self._load_agent_row(session.agent_id, session)
            return self._resolve_native_persona(
                session, agent_row, profile_slug=slug, profile_context=context, resolved_inputs=True
            ), agent_row
        return None, None

    def _prepare_spawn_memory(
        self, session: ChatSession, agent_row: dict, session_dir: Path, *, companion: bool
    ) -> Any:
        if not companion:
            from app.chat.session_memory import write_agent_notes

            early_admission.mark_startup("agent_notes_begin")
            write_agent_notes(session, session_dir)
            early_admission.mark_startup("agent_notes_done")
        early_admission.mark_startup("scoped_memory_begin")
        narrowed_subject = self._narrow_session_memory_rules(session, agent_row, session_dir)
        early_admission.mark_startup("scoped_memory_done")
        return narrowed_subject

    def _resolve_native_persona(
        self,
        session: ChatSession,
        agent_row: dict | None,
        *,
        profile_slug: str | None = None,
        profile_context: str | None = None,
        resolved_inputs: bool = False,
    ) -> ChatProfile | None:
        from app.chat.profile_context import resolve_session_profile

        profile = resolve_session_profile(
            session,
            slug=profile_slug if resolved_inputs else self._session_profiles.get(session.id),
            context=profile_context if resolved_inputs else self._session_profile_contexts.get(session.id),
        )
        if profile is not None or not agent_row:
            return profile
        from app.chat.toolset_snapshot import snapshot_for_session

        toolset = snapshot_for_session(session, agent_row)
        try:
            return agent_profile.build_profile(
                agent_row, surface=session.surface, user_email=session.user_email, toolset=toolset
            )
        except Exception:
            logger.exception(
                "agent profile build failed for agent_id=%s — falling back to static/default profile",
                session.agent_id,
            )
            return None

    def _remember_engine_tools(self, chat_id: str, fingerprint: str | None) -> None:
        known = self._engine_tool_fingerprint
        known.pop(chat_id, None)
        while len(known) >= _ENGINE_TOOL_FINGERPRINTS_MAX:
            known.pop(next(iter(known)))
        known[chat_id] = fingerprint

    async def _spawn_live(self, session: ChatSession) -> LiveSession:
        try:
            return await self._spawn_live_unnoted(session)
        except Exception as exc:
            self._note_chat_start_failure(session.id, exc)
            raise

    @early_admission.observe_workspace_startup
    async def _spawn_live_unnoted(self, session: ChatSession) -> LiveSession:
        """Spawn a fresh sandbox, register refs, start pump/wait tasks.

        Returns the new LiveSession registered in self._live. Does NOT await
        the pump/wait tasks — they run independently (Task 8 contract).

        Task 7: when ``session.agent_id`` resolves to an `agents` row with a
        non-empty ``system_prompt``, that row's DB-sourced ``ChatProfile``
        (``app.chat.agent_profile.build_profile``) takes precedence over the
        static ``self._session_profiles`` slug lookup — otherwise (no
        agent_id, agent missing, or empty system_prompt, as with the seeded
        default agent) today's behavior is unchanged bit-for-bit. A scope
        snapshot (audit trail — since V1d it describes what is live-enforced
        at the broker/RBAC seams, see ``app.chat.agent_profile``'s
        docstring) is recorded once the spawn has actually succeeded.
        """

        chat_id = session.id
        early_admission.mark_startup("load_agent_begin")
        agent_row = self._load_agent_row(session.agent_id, session)
        early_admission.mark_startup("load_agent_done")
        companion: CompanionResolution | None = None
        channel_seat = bool(getattr(session, "channel_thread_id", None))
        if is_action_mode_session(session):
            session_dir = self._prepare_action_session_dir(session)
        elif getattr(session, "channel_thread_id", None):
            session_dir = self._prepare_channel_session_dir(session)
        else:
            prepared_session = copy.deepcopy(session)
            prepared_agent = copy.deepcopy(agent_row)
            slug = self._session_profiles.get(chat_id)
            context = self._session_profile_contexts.get(chat_id)
            draft = copy.deepcopy(self._session_preview_skills.get(chat_id))
            session_dir, companion = await self._run_workspace_preparation(
                session,
                lambda: self._prepare_single_user_workspace(prepared_session, prepared_agent, slug, context, draft),
                threaded=True,
                measure_startup=True,
            )
            from src.session_analysis.skill_checks import check_session_skill

            check_skill = await self._run_workspace_preparation(
                session, lambda: check_session_skill(chat_id, session.user_email), threaded=True
            )
            if check_skill is not None:
                await self._run_workspace_preparation(
                    session,
                    lambda: self._workdir_mgr.materialize_preview_skill(
                        session_dir, session.user_email, check_skill.name, check_skill.text
                    ),
                )

        standing_version: str | None = None
        narrowed_subject: Any = None
        if agent_row is not None and not is_action_mode_session(session) and not channel_seat:
            memory_session = copy.deepcopy(session)
            memory_agent = copy.deepcopy(agent_row)
            narrowed_subject = await self._run_workspace_preparation(
                session,
                lambda: self._prepare_spawn_memory(
                    memory_session, memory_agent, session_dir, companion=companion is not None
                ),
            )

        from app.chat.memory_rules import (
            record_session_decision_delivery,
            record_session_memory_delivery,
            render_check_session_rules,
            session_decisions_text,
        )

        if not channel_seat:
            rule_session = copy.deepcopy(session)
            check_files = await self._run_workspace_preparation(
                session, lambda: render_check_session_rules(rule_session), threaded=True
            )
            if check_files is not None:
                await self._run_workspace_preparation(
                    session,
                    lambda: self._workdir_mgr.override_session_memory_rules(
                        session_dir, session.user_email, check_files
                    ),
                )
            await self._run_workspace_preparation(session, lambda: record_session_memory_delivery(rule_session))
            if check_files is None and narrowed_subject is not _RULES_WITHHELD:
                await self._run_workspace_preparation(
                    session,
                    lambda: record_session_decision_delivery(
                        rule_session, narrowed_subject, rendered=session_decisions_text(session_dir)
                    ),
                    threaded=True,
                )
        if agent_row is not None and not channel_seat:
            from src.standing_instructions import delivery as standing_delivery

            standing_session = copy.deepcopy(session)
            standing_version = await self._run_workspace_preparation(
                session, lambda: standing_delivery.materialize(standing_session, session_dir), threaded=True
            )
        if agent_row is not None:
            await asyncio.to_thread(
                agent_profile.record_snapshot, session.id, copy.deepcopy(agent_row), session.user_email
            )
        early_admission.mark_startup("tool_fingerprint_begin")
        tool_fingerprint = await self._run_workspace_preparation(session, _current_tool_fingerprint)
        early_admission.mark_startup("tool_fingerprint_done")
        handle = await self._spawn_runner(session, session_dir, refresh_standing=False)
        import time as _t

        fast_ref_published = False
        live = None

        # #867: the sandbox now exists (spawned) but its kill-on-exit
        # `wait_task` is not wired yet. If any post-spawn setup below raises —
        # a DB `set_sandbox_ref`, a broken-pipe on `_push_ticket_frame` when the
        # runner died on boot (the runner-import P0), a task-creation error — the
        # microVM would be orphaned: nothing tears it down, and with
        # `lifecycle.on_timeout=pause` it later pauses and persists (billable).
        # Destroy it here and drop the half-registered `live` before propagating,
        # so failure never leaves a zombie for the reaper to miss.
        try:
            live = LiveSession(
                chat_id=chat_id,
                user_email=session.user_email,
                state=SessionState.ACTIVE,
                handle=handle,
                started_at=datetime.now(UTC),
                last_activity=datetime.now(UTC),
                surface=getattr(session.surface, "value", str(session.surface)),
                sinks=[],
                session_dir=session_dir,
                active_since=_t.monotonic(),
                agent_id=session.agent_id,
                profile=getattr(session, "profile", None),
                artifact_bound=companion is not None,
                companion_fingerprint=companion.pin_fingerprint if companion is not None else None,
                # Track C7: from the row, never a default — see
                # `_delegation_depth_of`.
                delegation_depth=self._delegation_depth_of(session),
                channel_seat=channel_seat,
                sp_links_user=not channel_seat,
                copilot_preparation_allowed=True,
                expected_runner_protocol=getattr(self, "_copilot_contracts", {}).get(chat_id, (None, None, None))[2],
            )
            # TEAG-214 Devin finding: seed turn_id from persisted history so a
            # crash-respawn/post-restart spawn of an ALREADY-turned
            # conversation isn't misread by session_counts_toward_cap as
            # "never turned" — see _last_turn_marker's docstring.
            live.turn_id = self._last_turn_marker(chat_id)
            live.standing_instructions_version = standing_version
            live.own_settings_version = await self._own_settings_version_of(agent_row, channel_seat)
            recorded = tool_fingerprint
            if (
                getattr(self._runtime_for_session(session).provider, "sandbox_outlives_handle", False) is True
                and live.turn_id is not None
            ):
                recorded = self._engine_tool_fingerprint.get(chat_id)
            if chat_id in self._engine_retire_failures:
                recorded = None
            self._remember_engine_tools(chat_id, recorded)
            live.tool_set_fingerprint = recorded
            if not channel_seat:
                await turn_record.on_spawn(live, session, materialized=True)
            await self._durable.adopt(live)
            self._live[chat_id] = live
            await self._claim_routing_lease(chat_id)
            if live.expected_runner_protocol == 5:
                published = await asyncio.to_thread(self._repo.get_session, chat_id)
                if published is None or (
                    published.sandbox_id,
                    published.runner_pid,
                    published.relay_protocol_version,
                ) != (handle.sandbox_id, handle.pid, 5):
                    raise ChatOwnedElsewhere(chat_id)
                fast_ref_published = True
            elif live.expected_runner_protocol == 4:
                publishing = self._own_runner_install(
                    asyncio.to_thread(
                        self._repo.compare_and_set_runner_ref,
                        chat_id,
                        sandbox_id=handle.sandbox_id,
                        runner_pid=handle.pid,
                        expected_sandbox_id=None,
                        expected_runner_pid=None,
                        owner_gateway=routing.this_gateway_id(),
                        owner_generation=live.owner_generation,
                        new_protocol_version=0,
                    )
                )
                try:
                    fast_ref_published = await asyncio.shield(publishing)
                except asyncio.CancelledError:
                    fast_ref_published = await self._settle_runner_install(publishing)
                    raise
                if not fast_ref_published:
                    raise ChatOwnedElsewhere(chat_id)
            else:
                self._repo.set_sandbox_ref(
                    chat_id, sandbox_id=handle.sandbox_id, runner_pid=handle.pid, fresh_runner=True
                )
            # Broker: push the session's initial main+mcp tickets before the
            # session is considered ready to serve messages.
            await self._push_ticket_frame(live)
            pump_task = asyncio.create_task(self._pump_subprocess_to_ws(live))
            wait_task = asyncio.create_task(self._wait_for_exit_and_respawn(live, session_dir))
            live.tasks = [pump_task, wait_task]
            live.current_pump = pump_task
            live.current_wait = wait_task
            # wave-2F task 4: start this session's inbound-stream consumer once,
            # for the LiveSession object's whole lifetime — see LiveSession.
            # inbound_task's docstring for why this is NOT part of `tasks`.
            live.inbound_task = asyncio.create_task(self._inbound_consumer_loop(live))
            return live
        except BaseException:
            contract = getattr(self, "_copilot_contracts", {}).get(chat_id)
            if contract and contract[:2] == (handle.sandbox_id, handle.pid) and contract[2] in (4, 5):
                if self._live.get(chat_id) is live:
                    self._live.pop(chat_id, None)
                    self._drop_run_dispatch(chat_id)
                cleanup = self._own_runner_install(
                    self._cleanup_fast_candidate(live, handle, ref_published=fast_ref_published)
                )
                await self._settle_runner_install(cleanup)
                raise
            self._live.pop(chat_id, None)
            self._drop_run_dispatch(chat_id)
            await self._settle_runner_install(self._own_runner_install(self._unwind_spawned_runner(chat_id, handle)))
            raise

    async def _unwind_spawned_runner(self, chat_id: str, handle: SandboxHandle) -> None:
        try:
            await handle.kill(grace_sec=1.0)
        except Exception:
            logger.exception(
                "_spawn_live: sandbox teardown after post-spawn setup failure failed for %s — sandbox %s may leak",
                chat_id,
                getattr(handle, "sandbox_id", "?"),
            )
        try:
            self._repo.clear_sandbox_ref(chat_id)
        except Exception:
            logger.exception("_spawn_live: clear_sandbox_ref failed for %s", chat_id)
        try:
            self._revoke_native_tickets(chat_id)
        except Exception:
            logger.exception("_spawn_live: ticket revoke failed for %s", chat_id)
        try:
            await self._release_routing_lease(chat_id)
        except Exception:
            logger.exception("_spawn_live: routing lease release failed for %s", chat_id)
        await self._durable.release_chat(chat_id)

    # --- detach / linger / pause --------------------------------------------

    async def _replay_pending_approvals_to(self, live: LiveSession, sink, *, include_confirmation: bool = True) -> None:
        """Send every still-unanswered approval card to a newly seated sink.

        One rule for all three attach paths — ``_seat_sink``, ``add_sink`` and
        ``_ensure_slack_sink``. The last one appends straight into
        ``live.sinks`` and so missed the replay entirely: a Slack bridge
        rebuilt on the cross-gateway forwarded-message path stayed silent about
        a card already pending, and ``_renotify_unattended_approvals`` skipped
        it too because the stored frame's ``attended`` was already latched
        False (Devin Review on #1157).

        ``attended`` is re-derived rather than replayed: the stamp records who
        was attached when the request was RAISED, which is not a claim about
        who is attached now.

        Pending question cards ride along for the same reason: a browser
        attaching mid-question must get the card back or the AskUserQuestion
        call stalls until the gate's timeout with nothing on screen.

        A pending ``confirmation_required`` rides too (#2460) — UNLESS
        ``include_confirmation`` is False. That escape hatch exists for
        exactly one caller, ``_ensure_slack_sink``: it rebuilds a sink
        specifically because a forwarded user message is about to be
        delivered to this same ``live`` right after it returns
        (``_inbound_consumer_loop``, its only call site), and that message
        is itself what resolves the stall. Replaying the nudge there would
        tell the user to "continue" a turn their own message is in the
        middle of resuming (review on #2460) — a confusion approval
        and question cards don't share, since neither of THEIR replies
        resolves the gate that raised them, so they keep riding every
        attach path unconditionally.
        """
        attended = _approval_attended(live)
        pending = list(live.pending_approvals.values()) + list(live.pending_questions.values())
        if include_confirmation and live.pending_confirmation is not None:
            pending.append(live.pending_confirmation)
        for frame in pending:
            with contextlib.suppress(Exception):
                await sink.send_json({**frame, "attended": attended})

    @staticmethod
    def _admin_change_owner_id(live: LiveSession) -> str | None:
        owner = users_repo().get_by_email(live.user_email)
        return str(owner["id"]) if owner is not None and owner.get("id") else None

    @staticmethod
    def _admin_change_frame(row: dict, now: datetime) -> dict:
        from app.chat import admin_changes

        view = admin_changes.public_view(row, now)
        preview = view.get("preview") if isinstance(view.get("preview"), dict) else {}
        if row.get("policy") == "allow":
            return {
                "type": "admin_change_done",
                "request_id": view["request_id"],
                "summary": preview.get("summary"),
                "category": view.get("category"),
                "status": view.get("result_status"),
                "failed": view["state"] == "failed",
                "turn_id": view.get("turn_id"),
            }
        if view["state"] == "pending":
            return {
                "type": "admin_change_request",
                "request_id": view["request_id"],
                "digest": view.get("digest"),
                "expires_at": view.get("expires_at"),
                "preview": view.get("preview"),
                "turn_id": view.get("turn_id"),
            }
        return {
            "type": "admin_change_resolved",
            "request_id": view["request_id"],
            "state": view["state"],
            "result_status": view.get("result_status"),
            "state_reason": view.get("state_reason"),
            "turn_id": view.get("turn_id"),
        }

    def _admin_change_frames_for(self, live: LiveSession, change_id: str) -> list[dict]:
        from src.repositories import chat_admin_changes_repo

        row = chat_admin_changes_repo().get(change_id)
        if row is None or str(row.get("chat_session_id")) != live.chat_id:
            return []
        if str(row.get("user_id")) != self._admin_change_owner_id(live):
            return []
        return [self._admin_change_frame(row, datetime.now(UTC))]

    def _admin_state_for_attach(self, live: LiveSession) -> list[dict]:
        from app.auth.admin_gate import chat_admin_writes_on
        from app.chat import admin_changes
        from src.repositories import chat_admin_changes_repo, chat_outside_content_repo

        if not chat_admin_writes_on():
            return []
        user_id = self._admin_change_owner_id(live)
        if user_id is None:
            return []
        now = datetime.now(UTC)
        frames: list[dict] = []
        rows = chat_admin_changes_repo().list_for_session(live.chat_id, user_id)
        for row in reversed(rows):
            state = admin_changes.effective_state(row, now)
            if row.get("policy") != "ask":
                if state in ("executed", "failed"):
                    frames.append(self._admin_change_frame(row, now))
                continue
            if state == "pending":
                frames.append(self._admin_change_frame(row, now))
            elif state == "approved":
                pending_row = {**row, "state": "pending", "expires_at": None}
                frames.append(self._admin_change_frame(pending_row, now))
                frames.append(self._admin_change_frame(row, now))
            elif state in ("executed", "failed", "declined", "expired"):
                frames.append(self._admin_change_frame(row, now))
        marks = chat_outside_content_repo().uncleared(live.chat_id)
        if marks:
            frames.append(self._outside_content_frame(marks))
        return frames

    @staticmethod
    def _outside_content_frame(marks: list[dict]) -> dict:
        sources = []
        for mark in marks:
            first_seen = mark.get("first_seen_at")
            sources.append(
                {
                    "source_kind": mark.get("source_kind"),
                    "source_label": mark.get("source_label"),
                    "first_seen_at": first_seen.isoformat() if isinstance(first_seen, datetime) else first_seen,
                }
            )
        return {"type": "outside_content", "tainted": bool(sources), "sources": sources}

    async def _replay_admin_state_to(self, live: LiveSession, sink, participant_email: str) -> None:
        if live.surface != Surface.WEB.value or participant_email != live.user_email:
            return
        with contextlib.suppress(Exception):
            for frame in await asyncio.to_thread(self._admin_state_for_attach, live):
                await sink.send_json(stamp_frame(live.chat_id, frame))

    async def _deliver_admin_change(self, live: LiveSession, change_id: str) -> None:
        if not change_id or live.surface != Surface.WEB.value:
            return
        for frame in await asyncio.to_thread(self._admin_change_frames_for, live, change_id):
            await self._broadcast(live, frame, only_to=live.user_email)

    def _outside_content_marks(self, live: LiveSession) -> list[dict]:
        from src.repositories import chat_outside_content_repo

        return chat_outside_content_repo().uncleared(live.chat_id)

    async def _deliver_outside_content(self, live: LiveSession) -> None:
        if live.surface != Surface.WEB.value:
            return
        marks = await asyncio.to_thread(self._outside_content_marks, live)
        await self._broadcast(live, self._outside_content_frame(marks), only_to=live.user_email)

    async def _renotify_unattended_approvals(self, live: LiveSession) -> None:
        """Re-derive attendance for every pending card and nudge if it lapsed.

        The post-broadcast correction only covers the pump iteration that
        raised the request. A browser that leaves LATER — a clean detach, or a
        dead sink pruned by some subsequent broadcast — while the card is still
        pending would otherwise leave nobody holding it and nobody told: the
        same stall this branch exists to prevent, in a wider window
        (Devin Review on #1157). Idempotent: a card already marked unattended
        is not re-posted, and the Slack bridge dedupes by request_id anyway.

        A pending ``confirmation_required`` rides along too (review on
        #2460): the same "the pump iteration that raised it isn't the only
        moment a sink can be lost" gap applies to the tool-call-budget stall,
        which has no ``request_id`` to resolve — ``_resolve_if_unattended``
        is skipped for it, same as the post-broadcast correction below.
        """
        await self._push.sync_presence(live)
        self._push.cards_if_recipient_absent(live, self._turn_actor_email(live, live.turn_sender_email))
        pending = list(live.pending_approvals.values()) + list(live.pending_questions.values())
        if live.pending_confirmation is not None:
            pending.append(live.pending_confirmation)
        if not pending or _approval_attended(live):
            return
        for frame in pending:
            if frame.get("attended") is False:
                continue
            frame["attended"] = False
            poster_attr = _CARD_POSTER_ATTR.get(frame.get("type"), "_post_approval_request")
            for entry in list(live.sinks):
                poster = getattr(entry.sink, poster_attr, None)
                if poster is not None:
                    with contextlib.suppress(Exception):
                        await poster(frame)
            if frame.get("type") != "confirmation_required" and not frame.get("parked"):
                await self._resolve_if_unattended(live, frame)

    async def detach_sink(self, chat_id: str, ws) -> None:
        """Remove ws from the session's sink list. When the last sink leaves,
        trigger the on_detach policy (linger→pause or kill)."""
        live = self._live.get(chat_id)
        if live is None:
            return
        live.sinks = [e for e in live.sinks if e.sink is not ws]
        # The card holder may have just left; tell whoever is still listening.
        await self._renotify_unattended_approvals(live)
        if not live.sinks:
            self._on_all_sinks_gone(live)

    def _already_accepted(self, chat_id: str, client_msg_id: str) -> bool:
        """Whether ``client_msg_id`` was already accepted for ``chat_id``."""
        return (chat_id, client_msg_id) in self._accepted_msg_ids

    def _note_accepted(self, chat_id: str, client_msg_id: str | None) -> None:
        """Record an accepted submit so a re-delivery of it is dropped.

        No-op without an id — every pre-#1973 caller (Slack, headless, the
        agent runtime) keeps today's exactly-as-delivered behavior.
        """
        if not client_msg_id:
            return
        self._accepted_msg_ids[(chat_id, client_msg_id)] = None
        self._accepted_msg_ids.move_to_end((chat_id, client_msg_id))
        while len(self._accepted_msg_ids) > _ACCEPTED_MSG_IDS_MAX_ENTRIES:
            self._accepted_msg_ids.popitem(last=False)

    async def _fast_preparation_candidate(self, chat_id: str, user_email: str) -> bool:
        from app.chat.copilot_policy import fast_conversation_allowed, fast_conversation_fresh, selected_copilot

        if (
            self._shutting_down
            or not selected_copilot(self._config)
            or self._config.provider != "docker"
            or self._config.harness != "copilot"
            or self._is_kai_session(chat_id) is True
            or chat_id in self._live
            or chat_id in self._session_preview_skills
        ):
            return False
        session = await asyncio.to_thread(self._repo.get_session, chat_id)
        messages = await asyncio.to_thread(self._repo.list_messages, chat_id, limit=1)
        if (
            session is None
            or session.user_email != user_email
            or session.message_count != 0
            or not await asyncio.to_thread(fast_conversation_allowed, session, config=self._config)
            or not await asyncio.to_thread(fast_conversation_fresh, session, self._repo)
            or messages
        ):
            return False
        return await self._preparation_owner_free(chat_id)

    async def _runtime_preparation_candidate(self, chat_id: str, user_email: str) -> bool:
        from app.chat.copilot_policy import copilot_enabled, selected_copilot

        if (
            self._shutting_down
            or not selected_copilot(self._config)
            or self._config.provider != "docker"
            or self._config.harness != "copilot"
            or self._is_kai_session(chat_id) is True
            or chat_id in self._live
            or chat_id in self._session_preview_skills
            or not await asyncio.to_thread(copilot_enabled, self._config)
        ):
            return False
        session = await asyncio.to_thread(self._repo.get_session, chat_id)
        if (
            session is None
            or session.user_email != user_email
            or getattr(session.surface, "value", session.surface) != Surface.WEB.value
            or session.archived
            or getattr(session, "channel_thread_id", None) is not None
        ):
            return False
        return await self._preparation_owner_free(chat_id)

    async def _preparation_owner_free(self, chat_id: str) -> bool:
        owner = await asyncio.to_thread(chat_turns_repo().get_owner, chat_id)
        return bool(
            owner is None
            or (
                owner.get("quiesce_generation") is None
                and (owner.get("lease_live") is not True or owner.get("owner_gateway") == routing.this_gateway_id())
            )
        )

    async def _expire_prepared_runtime(self, live: LiveSession, turn_marker: str | None) -> None:
        try:
            await asyncio.sleep(min(_PREWARM_IDLE_SECONDS, max(0, self._config.idle_grace_seconds)))
            async with self._get_session_lock(live.chat_id):
                if (
                    self._live.get(live.chat_id) is not live
                    or live.state != SessionState.ACTIVE
                    or live.sinks
                    or live.turn_in_flight
                    or live.turn_id != turn_marker
                    or self._agent_job_turns.holds_chat(live.chat_id)
                ):
                    return
                if self._config.on_detach == "kill":
                    await self._kill_locked(live.chat_id, reason="unused_preparation")
                    return
            if live.sinks or live.turn_in_flight or live.state != SessionState.ACTIVE:
                return
            await self._pause_live(live)
        except Exception:
            logger.debug("chat %s: unused preparation release failed", live.chat_id, exc_info=True)

    async def _expire_prepared_conversation(self, live: LiveSession) -> None:
        try:
            await asyncio.sleep(min(_PREWARM_IDLE_SECONDS, max(0, self._config.idle_grace_seconds)))
            async with self._get_session_lock(live.chat_id):
                if (
                    self._live.get(live.chat_id) is not live
                    or live.sinks
                    or live.turn_in_flight
                    or live.turn_id is not None
                    or live.owner_generation is None
                ):
                    return
                row = await asyncio.to_thread(self._repo.get_session, live.chat_id)
                if (
                    row is None
                    or row.message_count != 0
                    or live.handle is None
                    or (row.sandbox_id, row.runner_pid) != (live.handle.sandbox_id, live.handle.pid)
                    or not await self._retire_fixed_refs(
                        row, expected_owner=(routing.this_gateway_id(), live.owner_generation)
                    )
                ):
                    return
                await self._kill_locked(live.chat_id, reason="unused_preparation", refs_cleared=True)
        except Exception:
            logger.debug("chat %s: unused preparation cleanup failed", live.chat_id, exc_info=True)

    async def prepare_session(self, chat_id: str, user_email: str) -> bool:
        """Ask the provider to build this chat's sandbox before a turn needs it.

        Speculative work on a bet the user is about to type. It is started and
        left running: the caller is an HTTP request the browser fires on focus
        and must not wait on, and the provider's own call can legitimately take
        most of a minute (a container start plus a whole agent boot).

        Returns whether a pre-warm was STARTED — ``False`` covers "one is
        already running", "one ran moments ago", and "this provider does not
        pre-warm", none of which are failures. The result of the pre-warm
        itself is deliberately not reported anywhere a user can see: if it
        fails, the next message pays the cost it would have saved, which is
        exactly today's behaviour.
        """
        # Refused once the drain has begun: `shutdown` cancels the pre-warms it
        # can see, and a task registered after that snapshot would outlive it —
        # still minting credentials and talking to the engine while the
        # repositories it uses are being closed. Same gate every other entry
        # point consults.
        if self._shutting_down:
            return False

        now = time.monotonic()
        # Prune before testing, so the map cannot grow with one entry per chat
        # this process has ever served.
        self._prewarm_started_at = {
            cid: at for cid, at in self._prewarm_started_at.items() if now - at < _PREWARM_COOLDOWN_SECONDS
        }
        if chat_id in self._prewarm_inflight or chat_id in self._prewarm_started_at:
            return False
        native = self._config.provider == "docker" and await self._fast_preparation_candidate(chat_id, user_email)
        runtime = (
            not native
            and self._config.provider == "docker"
            and await self._runtime_preparation_candidate(chat_id, user_email)
        )
        if not native and not runtime and not self._runtime_for_session(chat_id).provider.can_prepare:
            return False
        session = await asyncio.to_thread(self._repo.get_session, chat_id)
        provider = self._runtime_for_session(session).provider
        prepare_extra: dict = {}
        if session is not None and getattr(self, "_computer_provider", None) is not None:
            try:
                computer = await self._computer_for_session(session, raise_resolver_errors=True)
            except Exception:
                return False
            if computer is not None:
                if computer["status"] == "running":
                    return False
                provider = self._computer_provider
                prepare_extra = {"computer": computer}
                native = False
                runtime = False
        if not native and not runtime and not provider.can_prepare:
            return False
        if session is not None and (
            self._foreign_runtime_ref(session) is not None
            or (self._current_runtime() == "kai-agent" and runtime_handoff.engine_seed_pending(chat_id))
        ):
            return False
        prepare = provider.prepare
        if chat_id in self._prewarm_inflight or chat_id in self._prewarm_started_at:
            return False
        if (native or runtime) and len(self._prewarm_inflight) >= max(1, self._config.docker_max_total_sandboxes):
            return False
        self._prewarm_started_at[chat_id] = now
        self._prewarm_inflight.add(chat_id)

        async def _run() -> None:
            try:
                if native:
                    async with asyncio.timeout(_PREWARM_STARTUP_SECONDS), self._get_session_lock(chat_id):
                        if not await self._fast_preparation_candidate(chat_id, user_email):
                            return
                        self._prewarm_fast_ids.add(chat_id)
                        live = await self._ensure_live_locked(chat_id)
                        if not live.sinks and not live.turn_in_flight:
                            expiry = asyncio.create_task(self._expire_prepared_conversation(live))
                            live.linger_task = expiry
                            self._prewarm_tasks.add(expiry)
                            expiry.add_done_callback(self._prewarm_tasks.discard)
                elif runtime:
                    async with asyncio.timeout(_PREWARM_STARTUP_SECONDS), self._get_session_lock(chat_id):
                        if not await self._runtime_preparation_candidate(chat_id, user_email):
                            return
                        live = await self._ensure_live_locked(chat_id)
                        if not live.sinks and not live.turn_in_flight:
                            self._cancel_linger(live)
                            expiry = asyncio.create_task(self._expire_prepared_runtime(live, live.turn_id))
                            live.linger_task = expiry
                            self._prewarm_tasks.add(expiry)
                            expiry.add_done_callback(self._prewarm_tasks.discard)
                else:
                    await prepare(chat_id=chat_id, user_email=user_email, **prepare_extra)
            except Exception:
                logger.debug("chat %s: pre-warm failed", chat_id, exc_info=True)
            finally:
                self._prewarm_fast_ids.discard(chat_id)
                self._prewarm_inflight.discard(chat_id)

        task = asyncio.create_task(_run())
        # Hold a reference until it settles: a bare create_task is only weakly
        # referenced by the loop, and a pre-warm collected mid-flight would
        # cancel the very work it exists to do.
        self._prewarm_tasks.add(task)
        task.add_done_callback(self._prewarm_tasks.discard)
        return True

    def executing_turn_id(self, chat_id: str) -> str | None:
        live = self._live.get(chat_id)
        if live is not None:
            return live.turns_undone[0] if live.turns_undone else None
        return read_executing_turn(chat_id)

    def is_turn_in_flight(self, chat_id: str) -> bool:
        """Whether ``chat_id`` has a turn running right now.

        #1973: a browser that reloads mid-answer has no way to know a turn is
        still running — it reloads persisted history (which ends on the user's
        own question, because the answer is not persisted until the turn ends)
        and then waits on a WebSocket whose attach can take seconds to resume
        a sandbox. For that whole window the page looked idle: no spinner, no
        Stop button, nothing. ``POST /sessions/{id}/ticket`` reports this so
        the client can paint the working state before the socket is up.

        False for a session this process does not host — an api-role replica
        has no ChatManager at all (the endpoint degrades to False there), and
        a session owned by another gateway answers over its own socket.
        """
        live = self._live.get(chat_id)
        return bool(live is not None and live.turn_in_flight)

    # ------------------------------------------------------------------
    # Per-user session status (app/chat/session_status.py)
    # ------------------------------------------------------------------

    def _note_turn_outcome(self, live: LiveSession, outcome: str) -> None:
        """Record what ended ``live``'s current turn, keeping the worst news.

        Several frames can each have an opinion within one turn (a cancel
        followed by the runner's own ``done``, a budget stall followed by an
        error), and the user cares about the most disruptive one — so an
        outcome only ever ratchets UP the ranking, never back down to
        ``completed``. Reset to ``None`` when the next turn is delivered.
        """
        rank = _TURN_OUTCOME_RANK
        current = live.last_turn_outcome
        if current is None or rank.get(outcome, 0) > rank.get(current, 0):
            live.last_turn_outcome = outcome
        live.turn_outcome = live.last_turn_outcome

    def _record_answer_ended(self, live: LiveSession, turn_id: str | None) -> None:
        outcome = live.turn_outcome
        last_assistant = live.turn_last_assistant or {}
        sender_email = live.turn_sender_email
        first_token_ms = live.turn_first_token_ms
        live.turn_first_token_ms = None
        live.turn_outcome = None
        live.turn_last_assistant = None
        live.turn_sender_email = None
        if turn_id is None or outcome is None:
            return
        surface = str(getattr(live.surface, "value", live.surface) or "")
        started = live.turn_opened_at
        duration_ms = None if started is None else int((time.perf_counter() - started) * 1000)
        if outcome == "completed":
            self._push.answer_completed(live, turn_id, self._turn_actor_email(live, sender_email))
        product_events.record(
            "chat.answer_ended",
            actor=self._turn_actor_email(live, sender_email) or live.user_email,
            object_id=live.chat_id,
            ok=outcome == "completed",
            error_type=live.turn_error_kind or (outcome if outcome != "completed" else None),
            duration_ms=duration_ms,
            client_kind=client_kind_for_surface(surface),
            source_ref=("chat_turn", turn_id),
            upsert=True,
            attrs={
                "outcome": outcome,
                "chat_surface": surface,
                "turn_id": turn_id,
                "first_token_ms": first_token_ms,
                "tokens_in": last_assistant.get("tokens_in"),
                "tokens_out": last_assistant.get("tokens_out"),
                "model": last_assistant.get("model"),
            },
        )

    def _publish_status(self, live: LiveSession, *, outcome: str | None = None, state: str | None = None) -> None:
        """Publish ``live``'s status to its owner's channel — if it changed.

        Called from every site where ``turn_in_flight`` flips or a pending
        approval/question dict changes. Two properties make that safe to
        sprinkle liberally:

        - **Change detection.** Only a ``(state, outcome)`` pair different
          from the last published one goes out, so the ``assistant_message``
          and the ``done`` right behind it — which both end the same turn —
          produce ONE idle frame, not two, and a caller never has to reason
          about whether some other path already published.
        - **It cannot fail into the caller.** A status frame is decoration
          on a rail row; the turn that produced it is not. Everything below
          is wrapped, including the derivation, so an unexpected shape can
          never take down a frame pump or a teardown path.

        ``outcome`` is only consulted at ``idle`` (see ``build_status``) and
        defaults to whatever the turn recorded on its way out
        (``last_turn_outcome`` / ``turn_error_kind``). ``state`` overrides
        the derivation and exists for exactly one situation: a runner that
        DIED with a turn in flight or a card pending. The derivation would
        keep reporting ``running``/``awaiting_approval`` there, and the
        underlying flags must NOT be cleared to fix that (``_partial_save``
        keys the interrupted-answer write on ``turn_in_flight``).
        """
        if getattr(live, "channel_seat", False):
            return
        try:
            resolved_state = state if state is not None else derive_state(live)
            resolved_outcome = None
            if resolved_state == "idle":
                resolved_outcome = outcome if outcome is not None else live.last_turn_outcome
            pair = (resolved_state, resolved_outcome)
            # "Nothing changed" is only true when nothing is left undelivered: a
            # partial failure may have stored a NEWER snapshot than the last
            # delivered pair (snapshot idle, fan-out dropped), and the next
            # turn's `running` then equals the last delivered pair while the
            # snapshot still says idle — that must publish, not return.
            if pair == live.last_published_status and live.pending_status_payload is None:
                return
            # Recorded only once the writes landed: a publish dropped by a
            # coordination outage must leave the pair "unsent", so the next
            # call with the same pair — the `done` behind an `assistant_message`
            # — retries it instead of standing behind a stale snapshot for its
            # whole TTL (review finding on #2564). The retry re-sends the SAME
            # payload, `at` included: a frame that did reach a browser before the
            # snapshot write failed arrives again byte-identical, which a client
            # deduping on (state, at) ignores, rather than as a fresh transition
            # that would re-light a tick the reader had already cleared. After a
            # success the pair is suppressed as before, so nothing doubles.
            pending = live.pending_status_payload
            if (
                pending is not None
                and (pending.get("state"), pending.get("outcome")) == pair
                and pending.get("turn_id") == live.turn_id
            ):
                # Same pair, same turn: the retry IS the earlier attempt.
                payload = pending
            else:
                payload = build_status(live, outcome=resolved_outcome, state=resolved_state)
            if publish_session_status(live.user_email, payload):
                live.last_published_status = pair
                live.pending_status_payload = None
            else:
                live.pending_status_payload = payload
        except Exception:
            logger.exception("session status publish failed for %s (non-fatal)", getattr(live, "chat_id", "?"))

    def turn_buffer_min_seq(self, chat_id: str) -> int | None:
        """Lowest ``seq`` currently held in ``chat_id``'s in-flight turn
        buffer (see ``LiveSession.turn_buffer`` / ``_seat_sink``), or
        ``None`` if the session isn't live or has no in-flight turn.

        Used by the reconnect-replay path (wave-2F task 3,
        ``app.api.chat._flush_gap_replay``) to avoid double-sending frames: a
        mid-turn reconnect's ``attach()`` call is about to replay the
        WHOLE turn buffer via ``_seat_sink`` regardless of what the client
        already saw (it has no notion of ``last_seq``), so the replay
        stream must not ALSO resend any frame at or past this seq — the
        two would otherwise double-deliver the tail of an in-flight turn.
        """
        live = self._live.get(chat_id)
        if live is None or not live.turn_buffer:
            return None
        seqs = [f["seq"] for f in live.turn_buffer if isinstance(f.get("seq"), int)]
        return min(seqs) if seqs else None

    def _cancel_linger(self, live: LiveSession) -> None:
        if live.linger_task is not None and not live.linger_task.done():
            live.linger_task.cancel()
        live.linger_task = None

    def _spawn_background(self, coro: Any) -> None:
        task = asyncio.create_task(coro)
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)

    def _on_all_sinks_gone(self, live: LiveSession) -> None:
        if self._config.on_detach == "kill" or live.chat_id in self.__dict__.get("_confined_step_chats", ()):
            if not self._agent_job_turns.holds_chat(live.chat_id):
                self._spawn_background(self.kill(live.chat_id, reason="ws_disconnect"))
                return
            self._cancel_linger(live)
            live.linger_task = asyncio.create_task(self._kill_after_bound_turns(live))
            return
        self._cancel_linger(live)
        live.linger_task = asyncio.create_task(self._linger_then_pause(live))

    async def _wait_for_bound_turns(self, live: LiveSession) -> bool:
        delay = 0.05
        while live.turn_in_flight or self._agent_job_turns.holds_chat(live.chat_id):
            if live.state != SessionState.ACTIVE:
                return False
            await asyncio.sleep(delay)
            delay = min(delay * 1.5, 1.0)
        return True

    async def _kill_after_bound_turns(self, live: LiveSession) -> None:
        if not await self._wait_for_bound_turns(live):
            return
        if live.sinks or live.state != SessionState.ACTIVE:
            return
        await self.kill(live.chat_id, reason="ws_disconnect")

    async def _linger_then_pause(self, live: LiveSession) -> None:
        # Wait for any in-flight turn to complete first. The spin must
        # also bail if the runner died (3× crash → SessionState.DEAD)
        # without ever emitting a `done` frame to clear `turn_in_flight`:
        # without this guard the loop would spin forever and the entry
        # in `_live` would leak (the reaper skips DEAD sessions).
        # Devin Review BUG_0001 follow-up from #605.
        # Backs off: an ordinary turn clears in milliseconds, but a turn
        # suspended on a pending approval holds `turn_in_flight` for the whole
        # approval timeout (default 300s) — 6000 wakeups at the old flat 20 Hz
        # for a session nobody is watching (review finding on #1145). Whether
        # such a turn should keep the sandbox warm at all is the separate
        # question of making approvals follow the attached client.
        if not await self._wait_for_bound_turns(live):
            return
        # Tier 1 grace window (docs/brainstorms/2026-07-23-chat-e2b-architecture-
        # comparison.md §5): keeps the sandbox warm for idle_grace_seconds after
        # the last sink detaches so a within-window follow-up (a new attach()
        # cancelling this task via _cancel_linger, or a message arriving and
        # seating a sink again) reuses the still-live sandbox instead of paying
        # a fresh cold spawn. Falls through to the same pause below once the
        # window elapses — the existing detach-linger/reaper machinery is
        # unchanged, only the sleep duration's canonical knob is renamed.
        await asyncio.sleep(self._config.idle_grace_seconds)
        if live.sinks or live.state != SessionState.ACTIVE:
            return  # a sink came back, or state already changed
        await self._pause_live(live)

    async def _pause_live(
        self, live: LiveSession, *, kill_on_failure: bool = True, interrupt_reason: str = "session_paused"
    ) -> None:
        """Snapshot the sandbox and mark the session PAUSED.

        Sets state=PAUSED FIRST so _wait_for_exit_and_respawn (which holds
        the crash-respawn loop) sees the state change and treats the
        subsequent EOF as intentional rather than a crash.
        Folds the current active segment into active_seconds_accum so the
        max_session_seconds cap counts only real active time.

        ``kill_on_failure=False`` makes a failed provider pause RAISE instead
        of quietly falling back to ``kill()`` here. Only the shutdown drain
        passes it, and it needs the difference: killing a session whose turn
        is in flight without first telling the user leaves the composer
        wedged in the "running" state forever, which is the exact bug the
        drain notice exists to fix — and the notice has to reach the sinks
        BEFORE kill() tears them down. The state is restored to ACTIVE either
        way, so the caller's own ``kill()`` still does teardown +
        partial-save.
        """
        # Fold active-time segment before changing state.
        if live.state == SessionState.ACTIVE:
            live.active_seconds_accum += time.monotonic() - live.active_since
        live.state = SessionState.PAUSED
        cancelled = list(live.tasks)
        for t in cancelled:
            t.cancel()
        # Drain the cancelled tasks before touching the provider: if pause()
        # fails and we fall back to kill(), an un-awaited pump task would be
        # orphaned and could write a frame into a handle kill() has already
        # torn down.
        if cancelled:
            await asyncio.gather(*cancelled, return_exceptions=True)
        live.tasks = []
        live.current_pump = None
        live.current_wait = None
        try:
            if live.handle is not None:
                binding = self._runtime_for_session(live)
                if binding.kind == "copilot-gateway":
                    session = await asyncio.to_thread(self._repo.get_session, live.chat_id)
                    if session is None or not await self._retire_fixed_refs(session):
                        raise SessionRuntimeUnavailable("The foreground executor could not be confirmed stopped")
                else:
                    await binding.provider.pause(live.handle)
        except Exception:
            live.state = SessionState.ACTIVE  # let kill() handle teardown + partial-save
            if not kill_on_failure:
                raise
            logger.exception("pause failed for %s — falling back to kill", live.chat_id)
            await self.kill(live.chat_id, reason="pause_failed")
            return
        self._interrupt_bound_turns(live, interrupt_reason)
        await self._install_runner(live, None)
        # A turn still in flight when the session parks has no future writer
        # in THIS process: the run id and the turn span live only in this
        # `LiveSession`, and a pause deliberately hands the sandbox to a
        # successor that builds a fresh one. Without this the original
        # `agent_runs` row sits `running` for ever — the phantom in-flight
        # run every other seam is careful to avoid.
        #
        # `session_paused` rather than the `no_answer` a bare synthesized
        # `done` would imply: a pause snapshots the sandbox rather than
        # ending the turn, so the successor may well resume it and deliver
        # the answer into the session. The run says exactly that much and
        # points at the transcript, the same honesty `agent_run_close.py`
        # applies to an exhausted wait — and it is `cancelled`, so a deploy
        # that parks every live session does not light every owner's
        # attention badge at once. `_close_turn` is idempotent, so a session
        # parked between turns costs nothing here.
        if live.turn_in_flight:
            self._close_turn(live, {"type": "done"}, reason="session_paused")
        self._repo.set_sandbox_paused_at(live.chat_id, datetime.now(UTC))

    def _delegation_depth_of(self, session: ChatSession) -> int:
        """The depth-1 delegation guard's input for ``session``, derived from
        durable state on every LiveSession construction (Track C7).

        The row's ``delegation_depth`` when the backend persists it; else the
        value this process recorded when it created the session (the frozen
        DuckDB backend); else it is unknown. Only an agent-API session
        (``Surface.API`` with an ``agent_id``) can be a delegate child —
        ``handle_delegation`` creates nothing else — so any other session of
        unknown depth is safely 0. An agent-API session of unknown depth (a
        Postgres row that predates the column, or a DuckDB row this process
        did not create) fails CLOSED: it is treated as already at the limit
        and may not delegate. The delegation-depth migration's backfill applies the same rule.
        """
        if session.delegation_depth is not None:
            return session.delegation_depth
        known = self._unpersisted_delegation_depth.get(session.id)
        if known is not None:
            return known
        if session.surface == Surface.API and session.agent_id is not None:
            return _MAX_DELEGATION_DEPTH
        return 0

    def _is_current_protocol(self, session: ChatSession) -> bool:
        from app.chat.copilot_choice import chosen_model
        from app.chat.copilot_policy import (
            FAST_CONVERSATION_PROTOCOL_VERSION,
            current_routing_policy,
            fast_conversation_allowed,
        )
        from app.chat.copilot_providers import default_model
        from app.chat.copilot_routing import current_ready
        from app.chat.types import COPILOT_ROUTING_PROTOCOL_VERSION

        if session.relay_protocol_version == 5:
            return False
        if session.relay_protocol_version == 0:
            return False
        if session.relay_protocol_version == FAST_CONVERSATION_PROTOCOL_VERSION:
            if (
                self._is_kai_session(session) is True
                or getattr(self._config, "harness", "claude-code") != "copilot"
                or not fast_conversation_allowed(session, config=self._config)
            ):
                return False
            owner = chat_turns_repo().get_owner(session.id)
            return bool(
                session.sandbox_id
                and session.runner_pid is not None
                and owner
                and owner.get("owner_gateway") == routing.this_gateway_id()
                and owner.get("lease_live") is True
                and owner.get("quiesce_generation") is None
            )
        if self._is_kai_session(session) is True:
            return True
        if (
            getattr(self._config, "harness", "claude-code") == "copilot"
            and current_routing_policy(self._config) is not None
        ):
            agent = agents_repo().get_by_id(session.agent_id, include_managed=True) if session.agent_id else None
            if (
                (agent is not None and agent.get("model"))
                or default_model(session.surface) is not None
                or chosen_model(session, self._config) is not None
            ):
                return (session.relay_protocol_version or 0) >= RELAY_PROTOCOL_VERSION
            if session.relay_protocol_version != COPILOT_ROUTING_PROTOCOL_VERSION:
                return False
            try:
                return current_ready(session)
            except Exception:
                logger.debug("Copilot readiness unavailable for %s", session.id, exc_info=True)
                return False
        return session.relay_protocol_version in (RELAY_PROTOCOL_VERSION, COPILOT_ROUTING_PROTOCOL_VERSION)

    async def _marketplace_snapshot_stale(self, session: ChatSession, sandbox_id: str | None) -> bool:
        from app.chat.workdir import MarketplaceIdentityUnavailable, MarketplaceSnapshotStale

        try:
            await asyncio.to_thread(self._workdir_mgr.require_session_marketplace_snapshot, session, sandbox_id)
        except MarketplaceSnapshotStale as exc:
            logger.info("session plugins: %s for %s; replacing its sandbox", exc, session.id)
            return True
        except MarketplaceIdentityUnavailable as exc:
            raise self._plugins_unverifiable(session, exc) from exc
        except Exception as exc:
            logger.warning("session plugins: snapshot check refused %s: %s", session.id, exc)
            raise SessionPluginsChanged(session.id) from exc
        return False

    def _plugins_unverifiable(
        self, session: Any, exc: Exception, live: LiveSession | None = None
    ) -> SessionPluginsChanged:
        cause = getattr(exc, "cause", "check_failed")
        if self._is_computer_session(live, session):
            logger.warning(
                "session plugins: %s has no identity (%s) and keeps its plugins across a respawn; refusing",
                session.id,
                cause,
            )
            return SessionPluginsChanged(session.id)
        logger.warning("session plugins: identity of %s unresolved (%s); asking the user", session.id, cause)
        return SessionPluginsUnverifiable(session.id, cause)

    async def _retained_marketplace_snapshot_stale(self, session: ChatSession | None) -> bool:
        if (
            session is None
            or not session.sandbox_id
            or self._is_kai_session(session)
            or is_action_mode_session(session)
        ):
            return False
        return await self._marketplace_snapshot_stale(session, session.sandbox_id)

    async def _clear_plugins_on_computer(self, session: ChatSession, computer: dict) -> None:
        from app.chat.durable_turns import owner_lease_seconds

        lease_seconds = await asyncio.to_thread(owner_lease_seconds)
        try:
            cleared = await asyncio.wait_for(
                self._computer_provider.clear_plugin_installs(computer), timeout=lease_seconds / 2
            )
        except TimeoutError:
            cleared = False
        if not cleared:
            raise await self._computer_start_failed(session, str(computer.get("id")), "computer_plugins_not_cleared")
        logger.info(
            "session plugins: cleared plugin installs on computer %s for %s; spawning there",
            computer.get("id"),
            session.id,
        )

    def _retire_native_refs(self, chat_id: str) -> None:
        self._revoke_native_tickets(chat_id)
        self._repo.clear_sandbox_ref(chat_id)

    async def _resume_live(self, live: LiveSession) -> None:
        try:
            await self._resume_live_unnoted(live)
        except Exception as exc:
            self._note_chat_start_failure(live.chat_id, exc)
            raise

    async def _resume_live_unnoted(self, live: LiveSession) -> None:
        """Resume a PAUSED in-memory session by reconnecting the sandbox.

        Concurrency: this method is reachable from THREE concurrent call
        sites — ``attach()`` (WS reconnect), ``send_user_message``'s
        direct-owner path, and ``_inbound_consumer_loop`` (which wakes on
        another gateway's ``publish_inbound`` even while this session is
        PAUSED and calls this to resume before delivering). Without
        serialization, two callers racing a single PAUSED session both pass
        the state check, both spawn/resume a sandbox, and one of the two
        results is never referenced again afterwards — a leaked, still
        billable sandbox — while the loser's stale pump/wait tasks are left
        running unmonitored. ``live._resume_lock`` (a plain per-LiveSession
        ``asyncio.Lock``) serializes the whole method body; the ``if
        live.state != PAUSED: return`` immediately after acquiring it is the
        actual guard — a caller that loses the race for the lock finds the
        session already ACTIVE (the winner finished while it waited) and
        returns without doing any spawn/resume work.

        No deadlock risk: none of ``attach()``/``send_user_message``/
        ``_inbound_consumer_loop`` hold ``live._resume_lock`` (or any lock
        this method needs) before calling in, and nothing this method calls
        (``_respawn_fresh``, ``self._provider.resume``, ``_push_ticket_frame``)
        re-enters ``_resume_live``, so the lock is acquired at most once per
        call and never re-acquired while already held.

        AC-G-resume-legacy: a session whose persisted
        ``relay_protocol_version`` (or same-process ``_known_protocol_sessions``
        record — see ``_is_current_protocol``) doesn't confirm a
        current-protocol runner is never reconnected via resume() — an old
        runner might not understand the ``ticket_push`` stdin frame — so we
        force a fresh spawn instead. Tier 1 (restart-invariant reuse): unlike
        the process-lifetime set alone, the persisted column means this no
        longer defaults to "legacy" on every process restart.
        """
        async with live._resume_lock:
            if live.state != SessionState.PAUSED:
                # Another caller already resumed this session while we were
                # waiting for the lock — nothing left to do.
                return
            if self._leaving_computer(live, None):
                return
            session = self._repo.get_session(live.chat_id)
            if session is not None and session.relay_protocol_version in (4, 5):
                live.expected_runner_protocol = session.relay_protocol_version
                live.fixed_credentials_ready.clear()

            # A paused companion is re-validated before it is handed a
            # runner back — reconnect or fresh spawn alike (B6). The live
            # stays PAUSED on refusal; nothing is destroyed or minted.
            await self._assert_companion_ok(session, stage="resume")
            plugins_refusal: SessionPluginsChanged | None = None
            try:
                plugins_stale = await self._retained_marketplace_snapshot_stale(session)
            except SessionPluginsChanged as exc:
                plugins_stale, plugins_refusal = False, exc
            await self._durable.renew_for_resume(live)
            if plugins_refusal is not None:
                raise plugins_refusal
            handoff = self._foreign_runtime_ref(session) if session is not None else None
            if (
                session is None
                or handoff is not None
                or plugins_stale
                or not self._is_current_protocol(session)
                or self._action_resume_rejected(session)
                or getattr(session, "channel_thread_id", None)
            ):
                # Destroy the old (paused, billable) sandbox BEFORE respawning —
                # _respawn_fresh overwrites sandbox_id via set_sandbox_ref, so
                # without this the paused microVM is orphaned and leaks until its
                # absolute TTL (mirror of the _resume_from_row legacy path; Devin
                refs_cleared = False
                if session is not None:
                    if plugins_stale:
                        await asyncio.to_thread(self._workdir_mgr.require_computer_plugin_clear, session.id)
                    if handoff is not None:
                        refs_cleared = await self._handoff_from_foreign_runtime(session, previous=handoff)
                    else:
                        refs_cleared = await self._destroy_old_sandbox(session)
                    if not refs_cleared:
                        self._repo.clear_sandbox_ref(live.chat_id)
                # Revoke the paused session's old broker tickets BEFORE _respawn_fresh
                # mints+pushes new ones — same as the non-legacy resume path below.
                # revoke_session deletes by session_id, so revoking after the fresh
                # mint would delete the ticket _respawn_fresh just pushed. Without
                # this, the old tickets linger (redeemable) until their TTL even
                # though the old sandbox is gone. (Devin review on #851)
                if not refs_cleared:
                    self._revoke_native_tickets(live.chat_id)
                await self._respawn_fresh(live)
                return
            if session.sandbox_id is None or session.runner_pid is None:
                await self._respawn_fresh(live)
                return
            import time as _t

            try:
                handle = await self._runtime_for_session(live).provider.resume(
                    sandbox_id=session.sandbox_id,
                    runner_pid=session.runner_pid,
                    env=self._provider_resume_env(session),
                )
            except Exception:
                logger.warning("resume failed for %s — fresh spawn fallback", live.chat_id)
                refs_cleared = False
                if _requires_verified_retirement(session):
                    refs_cleared = await self._destroy_old_sandbox(session)
                if not refs_cleared:
                    self._repo.clear_sandbox_ref(live.chat_id)
                await self._respawn_fresh(live)
                return
            await self._install_runner(live, handle)
            live.state = SessionState.ACTIVE
            live.active_since = _t.monotonic()
            # AC-G-resume-fresh: rotate tickets on every resume — the paused
            # window may have exceeded their TTL — before any further message is
            # forwarded. Revoke the old ones FIRST: revoke_session deletes by
            # session_id, so revoking after the fresh mint would delete the
            # tickets _push_ticket_frame just pushed.
            self._revoke_native_tickets(live.chat_id)
            await self._push_ticket_frame(live)
            pump_task = asyncio.create_task(self._pump_subprocess_to_ws(live))
            wait_task = asyncio.create_task(self._wait_for_exit_and_respawn(live, live.session_dir or Path("/tmp")))
            live.tasks = [pump_task, wait_task]
            live.current_pump = pump_task
            live.current_wait = wait_task
            self._repo.set_sandbox_paused_at(live.chat_id, None)
            # The pause cancelled every task in live.tasks — a title task still
            # awaiting the model included, which re-armed the flag on its way
            # out (TCRD-290). Retry now: nothing else would, since a finished
            # turn is not replayed.
            self._retry_auto_title_if_untitled(live)

    async def _destroy_old_sandbox(self, session: ChatSession) -> bool:
        sandbox_id = getattr(session, "sandbox_id", None)

        if _requires_verified_retirement(session):
            if not await self._retire_fixed_refs(session):
                raise SessionRuntimeUnavailable("The conversation's previous executor could not be confirmed stopped")
            return True

        if not sandbox_id:
            return False
        try:
            await self._runtime_for_session(session).provider.destroy(sandbox_id=sandbox_id)
        except Exception:
            logger.warning("failed to destroy old sandbox %s for %s (continuing)", sandbox_id, session.id)
        return False

    async def _retire_fixed_refs(
        self, session: ChatSession | None, *, expected_owner: tuple[str, int] | None = None
    ) -> bool:
        if session is None or not _requires_verified_retirement(session):
            return False
        sandbox_id, runner_pid, version = session.sandbox_id, session.runner_pid, session.relay_protocol_version
        if not isinstance(sandbox_id, str) or not isinstance(runner_pid, int) or version is None:
            return False
        from app.chat.critical_threads import critical_thread

        owner = await asyncio.to_thread(chat_turns_repo().get_owner, session.id)
        if owner is None or (owner.get("lease_live") is True and owner["owner_gateway"] != routing.this_gateway_id()):
            return False
        if expected_owner is not None and (owner["owner_gateway"], owner["generation"]) != expected_owner:
            return False

        async def hold():
            return await critical_thread(
                self._repo.hold_runner_owner,
                session.id,
                owner_gateway=owner["owner_gateway"],
                owner_generation=owner["generation"],
                lock_ref=(sandbox_id, runner_pid, version),
                retirement=True,
                require_expired=owner.get("lease_live") is not True,
                on_cancel=lambda held: held.release() if held is not None else None,
            )

        claim = await hold()
        if claim is None:
            return False
        try:
            await critical_thread(ticket_repo().revoke_session, session.id)
            if not await critical_thread(claim.commit_retirement_intent):
                return False
        finally:
            await critical_thread(claim.release)
        claim = await hold()
        if claim is None:
            return False
        try:
            if not await critical_thread(claim.retirement_intent_matches):
                return False
            if runtime_handoff.runtime_of_ref(sandbox_id) == "docker":
                terminated = await self._terminate_within_deadline(
                    sandbox_id, operation=self._release_foreign_docker_sandbox(session, verify=True)
                )
            else:
                terminated = await self._terminate_within_deadline(sandbox_id)
            if terminated is not True:
                return False
            cleared = bool(await critical_thread(claim.clear_retired_ref))
            if cleared and sandbox_id.startswith("copilot-gateway:"):
                self._gateway_runtime_provider().forget_terminated(sandbox_id)
            return cleared
        finally:
            await critical_thread(claim.release)

    async def _cleanup_fast_candidate(
        self, live: LiveSession | None, handle: SandboxHandle, *, ref_published: bool
    ) -> None:
        chat_id = live.chat_id if live is not None else handle.sandbox_id
        try:
            async with asyncio.timeout(agent_run_cancel.teardown_deadline_seconds()):
                if ref_published and live is not None:
                    current_live = self._live.get(live.chat_id)
                    if current_live is None or current_live is live:
                        row = await asyncio.to_thread(self._repo.get_session, live.chat_id)
                        if (
                            row is not None
                            and (row.sandbox_id, row.runner_pid, row.relay_protocol_version)
                            in (
                                (handle.sandbox_id, handle.pid, 0),
                                (handle.sandbox_id, handle.pid, 4),
                                (handle.sandbox_id, handle.pid, 5),
                            )
                            and live.owner_generation is not None
                        ):
                            await self._retire_fixed_refs(
                                row, expected_owner=(routing.this_gateway_id(), live.owner_generation)
                            )
                        return
                    identity = self._handle_runtime_identity(handle)
                    if identity is not None and self._handle_runtime_identity(current_live.handle) == identity:
                        return
                await getattr(handle, "dispose_unseated", handle.kill)(grace_sec=1.0)
        except Exception:
            logger.warning("Unseated fixed executor cleanup was not confirmed for %s", chat_id, exc_info=True)

    @staticmethod
    def _handle_runtime_identity(handle: Any) -> str | None:
        from app.chat.copilot_gateway_authority import gateway_reference

        reference = getattr(handle, "sandbox_id", None)
        return reference if gateway_reference(reference) else getattr(handle, "container_id", None)

    def _gateway_runtime_provider(self):
        from app.chat.copilot_gateway_provider import RetiredGatewayProvider

        return RetiredGatewayProvider()

    def _provider_for_reference(self, reference: str | None):
        computers = getattr(self, "_computer_provider", None)
        if computers is not None and isinstance(reference, str) and reference.startswith(COMPUTER_SANDBOX_PREFIX):
            return computers
        if isinstance(reference, str) and reference.startswith("copilot-gateway:"):
            return self._gateway_runtime_provider()
        return self._provider

    def _runtime_for_session(self, session: Any, *, fresh: bool = False):
        from app.chat.copilot_gateway_provider import SessionRuntimeBinding

        computers = getattr(self, "_computer_provider", None)
        if computers is not None and not fresh:
            target = session
            if isinstance(target, str):
                target = getattr(self, "_live", {}).get(target) or self._repo.get_session(target)
            if self._is_computer_session(target if isinstance(target, LiveSession) else None, target):
                return SessionRuntimeBinding("docker", computers, "native", _requires_verified_retirement(target))
        if isinstance(session, str):
            session = getattr(self, "_live", {}).get(session)
        reference = getattr(session, "sandbox_id", None)
        if isinstance(session, LiveSession):
            reference = getattr(session.handle, "sandbox_id", None)
            version = session.expected_runner_protocol
            if session.confirmed_runtime is not None:
                version = session.confirmed_runtime[3]
        else:
            version = getattr(session, "relay_protocol_version", None)
        if version == 5 or (isinstance(reference, str) and reference.startswith("copilot-gateway:")):
            return SessionRuntimeBinding("copilot-gateway", self._gateway_runtime_provider(), "copilot-gateway", True)
        kind: Literal["kai-agent", "docker"] = (
            "kai-agent" if getattr(self._provider, "provides_own_credentials", False) is True else "docker"
        )
        return SessionRuntimeBinding(
            kind, self._provider, "kai" if kind == "kai-agent" else "native", _requires_verified_retirement(session)
        )

    def _is_kai_session(self, session: Any) -> bool:
        if getattr(self._provider, "provides_own_credentials", False) is not True:
            return False
        return self._runtime_for_session(session).credential_policy == "kai"

    def _current_runtime(self, session: Any = None) -> str:
        """Which chat runtime this manager's provider is, by capability shape
        (the engine provider owns its credentials; native Docker does not) —
        the same discriminator every other provider branch here uses."""
        if session is not None:
            return self._runtime_for_session(session, fresh=True).kind
        return "kai-agent" if getattr(self._provider, "provides_own_credentials", False) is True else "docker"

    def _foreign_runtime_ref(self, session: ChatSession) -> str | None:
        """The runtime a session's sandbox ref belongs to when it is NOT this
        manager's — i.e. the instance's ``chat.provider`` changed since the
        conversation last ran — else ``None``."""
        sandbox_id = getattr(session, "sandbox_id", None)
        previous = runtime_handoff.runtime_of_ref(sandbox_id)
        if previous is None and not sandbox_id:
            previous = runtime_handoff.runtime_state(session.id).get("runtime")
        return previous if previous is not None and previous != self._current_runtime(session) else None

    async def _handoff_from_foreign_runtime(self, session: ChatSession, *, previous: str) -> bool:
        refs_cleared = _requires_verified_retirement(session)
        if refs_cleared:
            await self._destroy_old_sandbox(session)
        harvested = 0
        if previous == "kai-agent":
            harvested = await self._harvest_from_engine_before_handoff(session)
            runtime_handoff.mark(session.id, runtime_handoff.MARK_HANDOFF_FROM_ENGINE)
            runtime_handoff.unmark(session.id, runtime_handoff.MARK_OUTPUTS_RESTORED)
        else:
            if not refs_cleared:
                await self._release_foreign_docker_sandbox(session)
            await asyncio.to_thread(runtime_handoff.note_native_runtime_entry, session.id)
        logger.info(
            "runtime handoff: session %s continues on %s (was %s, ref %s, %d file(s) harvested first)",
            session.id,
            self._current_runtime(),
            previous,
            session.sandbox_id,
            harvested,
        )
        log_safe(
            user_id=_user_id_or_email(session.user_email),
            action="chat.runtime_handoff",
            resource=f"session:{session.id}",
            params={
                "from": previous,
                "to": self._current_runtime(),
                "sandbox_id": session.sandbox_id,
                "harvested": harvested,
            },
        )
        return refs_cleared

    async def _harvest_from_engine_before_handoff(self, session: ChatSession) -> int:
        from app.chat.runtime_workspace import WorkspaceTransferError, load_workspace, prepared_revision

        try:
            files = await asyncio.to_thread(load_workspace, session.id, revision=prepared_revision(self._repo, session))
        except WorkspaceTransferError as exc:
            raise _workspace_transfer_refusal(session.id, exc) from exc
        return len(files)

    def engine_history_seed(self, chat_id: str) -> str | None:
        if self._current_runtime() != "kai-agent" or not runtime_handoff.engine_seed_pending(chat_id):
            return None
        session = self._repo.get_session(chat_id)
        if session is None:
            return None
        runtime_handoff.note_engine_runtime_entry(chat_id)
        excerpt, _full = self._build_restore_bundle(session, history_file=False)
        return excerpt or None

    def engine_history_archive(self, chat_id: str) -> str | None:
        if not runtime_handoff.engine_seed_pending(chat_id):
            return None
        session = self._repo.get_session(chat_id)
        return runtime_handoff.history_archive(self._repo, session) if session is not None else None

    def _note_engine_answer(self, chat_id: str) -> None:
        if self._current_runtime() == "kai-agent" and runtime_handoff.engine_seed_pending(chat_id):
            runtime_handoff.note_engine_answer(chat_id)

    def _outputs_restore_pending(self, session: ChatSession) -> bool:
        """Whether this docker spawn must put the harvested outputs back:
        the conversation came from the engine — born there (uuid id) or
        handed over from it — and no docker spawn has restored them yet."""
        if runtime_handoff.runtime_state(session.id).get("runtime") == "kai-agent":
            return True
        if runtime_handoff.marked(session.id, runtime_handoff.MARK_OUTPUTS_RESTORED):
            return False
        return runtime_handoff.is_engine_born(session.id) or runtime_handoff.marked(
            session.id, runtime_handoff.MARK_HANDOFF_FROM_ENGINE
        )

    async def _release_foreign_docker_sandbox(self, session: ChatSession, *, verify: bool = False) -> bool | None:
        sandbox_id = getattr(session, "sandbox_id", None)
        if not sandbox_id:
            return None
        try:
            from app.chat.sandbox_runner_client import SandboxRunnerClient

            client = SandboxRunnerClient(timeout=5.0)
            if verify:
                before = await client.status(sandbox_id)
                if before.get("container") == "absent":
                    return True
                identity = before.get("container_id")
                if not isinstance(identity, str) or re.fullmatch(r"[0-9a-f]{64}", identity) is None:
                    return None
                await client.rm(sandbox_id, expected_container_id=identity)
                after = await client.status(sandbox_id)
                return after.get("container") == "absent" or (
                    after.get("container") == "stopped" and after.get("container_id") == identity
                )
            await client.rm(sandbox_id)
            logger.info("runtime handoff: released docker sandbox %s of %s", sandbox_id, session.id)
        except Exception as exc:
            raise SessionRuntimeInfrastructureFailure(
                "The previous native sandbox must be stopped before switching runtimes"
            ) from exc
        return None

    def _restore_harvested_outputs(self, session: ChatSession, session_dir: Path) -> bool:
        from app.chat.runtime_workspace import WorkspaceTransferError, prepared_revision, restore_workspace

        try:
            restore_workspace(session.id, session_dir, revision=prepared_revision(self._repo, session))
        except WorkspaceTransferError as exc:
            raise _workspace_transfer_refusal(session.id, exc) from exc
        return True

    async def _resume_from_row(self, session: ChatSession) -> LiveSession | None:
        if self._leaving_computer(None, session):
            return None
        # Post-restart companion: validated BEFORE any reconnect (B6). On
        # refusal nothing is resumed, nothing is registered. The validated
        # profile is kept to re-materialize the overlay into the resumed
        # directory below — `prepare_session_dir` without it would strip the
        # companion CLAUDE.md/skill, and a later exec-profile respawn would
        # boot a plain runner from that directory.

        prepared_session = copy.deepcopy(session)
        slug = self._session_profiles.get(session.id)
        context = self._session_profile_contexts.get(session.id)
        companion_prof, agent_row = await self._run_workspace_preparation(
            session,
            lambda: self._prepare_resume_persona(prepared_session, slug, context),
            threaded=True,
        )
        prepared = await self._durable.prepare(session.id)
        if prepared is not None:
            refreshed = self._repo.get_session(session.id)
            if refreshed is None:
                raise SessionNotFound(session.id)
            session = refreshed
            if session.sandbox_id is None or session.runner_pid is None:
                return await self._spawn_live(session)
        cancelled_run = await self._refuse_cancelled_respawn(session.id, sandbox_id=session.sandbox_id)
        if cancelled_run is not None:
            raise AgentRunCancelled(session.id, cancelled_run)
        handoff = self._foreign_runtime_ref(session)
        if handoff is not None:
            refs_cleared = await self._handoff_from_foreign_runtime(session, previous=handoff)
            if not refs_cleared:
                self._repo.clear_sandbox_ref(session.id)
            elif _requires_verified_retirement(session):
                refreshed = await asyncio.to_thread(self._repo.get_session, session.id)
                if refreshed is None:
                    return None
                session = refreshed
            return await self._spawn_live(session)
        plugins_refusal: SessionPluginsChanged | None = None
        try:
            plugins_stale = await self._retained_marketplace_snapshot_stale(session)
        except SessionPluginsChanged as exc:
            plugins_stale, plugins_refusal = False, exc
        await self._durable.renew_prepared(session.id, prepared)
        if plugins_refusal is not None:
            raise plugins_refusal
        if plugins_stale:
            from app.chat.critical_threads import critical_thread

            await critical_thread(self._workdir_mgr.require_computer_plugin_clear, session.id)
            refs_cleared = await self._destroy_old_sandbox(session)
            if not refs_cleared:
                await critical_thread(self._retire_native_refs, session.id)
            elif _requires_verified_retirement(session):
                refreshed = await asyncio.to_thread(self._repo.get_session, session.id)
                if refreshed is None:
                    return None
                session = refreshed
            return await self._spawn_live(session)
        if self._action_resume_rejected(session) or getattr(session, "channel_thread_id", None):
            refs_cleared = await self._destroy_old_sandbox(session)
            if not refs_cleared:
                self._repo.clear_sandbox_ref(session.id)
            elif _requires_verified_retirement(session):
                refreshed = await asyncio.to_thread(self._repo.get_session, session.id)
                if refreshed is None:
                    return None
                session = refreshed
            return await self._spawn_live(session)
        if not self._is_current_protocol(session):
            # Force a fresh spawn rather than resume a possibly-legacy runner.
            # Destroy the old (paused, billable) sandbox BEFORE clearing its
            # ref — clear_sandbox_ref NULLs sandbox_paused_at, after which the
            # paused-TTL reaper can never find it, so skipping the destroy here
            # leaks one remote sandbox per resumable session on every restart (§11).
            refs_cleared = await self._destroy_old_sandbox(session)
            if not refs_cleared:
                self._repo.clear_sandbox_ref(session.id)
            elif _requires_verified_retirement(session):
                refreshed = await asyncio.to_thread(self._repo.get_session, session.id)
                if refreshed is None:
                    return None
                session = refreshed
            return await self._spawn_live(session)
        import time as _t

        if not is_action_mode_session(session):
            prepared_session = copy.deepcopy(session)
            prepared_agent = copy.deepcopy(agent_row)
            session_dir = await self._run_workspace_preparation(
                session,
                lambda: self._prepare_user_session_dir(
                    prepared_session, companion_prof, prepared_agent, ensure=True, check_previous_profile=True
                ),
            )
        try:
            handle = await self._runtime_for_session(session).provider.resume(
                sandbox_id=session.sandbox_id,
                runner_pid=session.runner_pid,
                env=self._provider_resume_env(session),
            )
        except Exception:
            logger.warning(
                "_resume_from_row failed for %s — destroying old sandbox + clearing refs for fresh spawn",
                session.id,
            )
            refs_cleared = await self._destroy_old_sandbox(session)
            if not refs_cleared:
                self._repo.clear_sandbox_ref(session.id)
            return None
        if is_action_mode_session(session):
            session_dir = self._prepare_action_session_dir(session, reuse=True)
        live = LiveSession(
            chat_id=session.id,
            user_email=session.user_email,
            state=SessionState.ACTIVE,
            handle=handle,
            started_at=datetime.now(UTC),
            last_activity=datetime.now(UTC),
            surface=getattr(session.surface, "value", str(session.surface)),
            sinks=[],
            session_dir=session_dir,
            active_since=_t.monotonic(),
            agent_id=session.agent_id,
            profile=getattr(session, "profile", None),
            # Unknown: this process never spawned the runner it just
            # reconnected, so a pinned companion respawns on its first turn
            # (see LiveSession.companion_fingerprint).
            artifact_bound=is_artifact_bound(session),
            companion_fingerprint="" if is_artifact_bound(session) else None,
            delegation_depth=self._delegation_depth_of(session),
            expected_runner_protocol=session.relay_protocol_version
            if session.relay_protocol_version in (4, 5)
            else None,
        )
        # TEAG-214 Devin finding: see _spawn_live's identical line.
        live.turn_id = self._last_turn_marker(session.id)
        await turn_record.on_spawn(live, session, materialized=False)
        await self._durable.adopt(live)
        self._live[session.id] = live
        await self._claim_routing_lease(session.id)
        self._repo.set_sandbox_paused_at(session.id, None)
        if is_action_mode_session(session):
            await asyncio.to_thread(action_dispatch.retire_session, session.id, "session_resumed")
        # This branch only runs when session.id IS a known-current-protocol
        # session (the legacy branch above returns early), but the runner's
        # relay memory does not survive the pause/resume round trip, so it
        # still needs a fresh ticket before serving messages.
        self._revoke_native_tickets(session.id)
        await self._push_ticket_frame(live)
        pump_task = asyncio.create_task(self._pump_subprocess_to_ws(live))
        wait_task = asyncio.create_task(self._wait_for_exit_and_respawn(live, session_dir))
        live.tasks = [pump_task, wait_task]
        live.current_pump = pump_task
        live.current_wait = wait_task
        # wave-2F task 4: see _spawn_live's identical line — this is the
        # other site that creates a brand-new LiveSession object (the
        # post-restart resume path), so it needs its own consumer start too.
        live.inbound_task = asyncio.create_task(self._inbound_consumer_loop(live))
        return live

    async def _recover_runner_before_respawn(self, live: LiveSession) -> ChatSession | None:
        handle = live.handle
        expected_ref = (getattr(handle, "sandbox_id", None), getattr(handle, "pid", None))
        await self._durable.recover_before_respawn(live)
        session = await asyncio.to_thread(self._repo.get_session, live.chat_id)
        if _requires_verified_retirement(session):
            if (
                session is None
                or live.handle is not handle
                or (session.sandbox_id, session.runner_pid) != expected_ref
                or live.owner_generation is None
            ):
                raise ChatTurnQuiescing(live.chat_id)
            if not await self._retire_fixed_refs(
                session, expected_owner=(routing.this_gateway_id(), live.owner_generation)
            ):
                raise ChatTurnQuiescing(live.chat_id)
            session = await asyncio.to_thread(self._repo.get_session, live.chat_id)
        return session

    async def _respawn_fresh(self, live: LiveSession) -> None:
        """Spawn a new sandbox for an existing LiveSession and replay history.

        Factored from _wait_for_exit_and_respawn's crash-respawn block so
        resume-failure and reaper-kill fallbacks can reuse it.
        """
        session = self._repo.get_session(live.chat_id)
        if session is None:
            return
        import time as _t

        # A companion is re-validated and its CURRENT persona re-materialized
        # before the runner is replaced (B6/B7); a refusal propagates and no
        # runner is spawned.
        session = await self._recover_runner_before_respawn(live)
        if session is None:
            return
        cancelled_run = await self._refuse_cancelled_respawn(
            live.chat_id, sandbox_id=getattr(session, "sandbox_id", None), live=live
        )
        if cancelled_run is not None:
            raise AgentRunCancelled(live.chat_id, cancelled_run)
        session_dir = await self._prepare_companion_respawn(session, live, stage="respawn")
        if session_dir is None:
            session_dir = live.session_dir
            if session_dir is None:
                prepared_session = copy.deepcopy(session)
                session_dir = await self._run_workspace_preparation(
                    session, lambda: self._prepare_user_session_dir(prepared_session)
                )
        tool_fingerprint = _current_tool_fingerprint()
        try:
            new_handle = await self._spawn_runner(session, session_dir)
        except Exception:
            live.state = SessionState.DEAD
            self._publish_status(live, outcome="error", state="idle")
            raise
        # Defense in depth (wave-2F final review F2): a kill() — or a
        # lost-ownership teardown — can race this spawn window from a call
        # path that does NOT hold the per-chat_id session lock
        # (``_resume_live`` reached via the inbound consumer or
        # send_user_message's already-live PAUSED branch; kill() itself now
        # takes the session lock, which covers the attach()/takeover path,
        # but cannot serialize against those). If this LiveSession was torn
        # down mid-spawn (state flipped to DEAD, or it is no longer the
        # registered ``_live`` entry for its chat_id), registering the
        # just-spawned sandbox would resurrect sandbox refs onto an
        # archived/killed row and leave the sandbox untracked (billable)
        # forever — destroy it and bail instead.
        if live.state == SessionState.DEAD or self._live.get(live.chat_id) is not live:
            logger.warning(
                "respawn for %s raced a teardown — destroying the just-spawned sandbox %s instead of registering it",
                live.chat_id,
                new_handle.sandbox_id,
            )
            try:
                await new_handle.kill(grace_sec=1.0)
            except Exception:
                logger.exception("kill of orphaned respawn sandbox %s failed", new_handle.sandbox_id)
                try:
                    await self._provider_for_reference(new_handle.sandbox_id).destroy(sandbox_id=new_handle.sandbox_id)
                except Exception:
                    logger.warning("destroy fallback for orphaned respawn sandbox %s failed", new_handle.sandbox_id)
            return
        await self._install_runner(live, new_handle, fresh_runner=True)
        live.tool_set_fingerprint = tool_fingerprint
        live.state = SessionState.ACTIVE
        live.active_since = _t.monotonic()
        if await self._push_respawned_runner_tickets(live):
            await self._broadcast(live, {"type": "ready"})
        # Conversation continuity for the fresh runner now travels as a
        # restored-context transcript uploaded in _spawn_runner (see
        # _build_restore_context) — full user+assistant history appended
        # to the agent's system prompt, instead of replaying the last 3
        # raw user messages over stdin (which dropped assistant/tool
        # context and ran one full LLM turn per replayed message).
        old_pump = live.current_pump
        if old_pump is not None and not old_pump.done():
            old_pump.cancel()
            try:
                await old_pump
            except (asyncio.CancelledError, Exception):
                pass
        if old_pump is not None and old_pump in live.tasks:
            live.tasks.remove(old_pump)
        new_pump = asyncio.create_task(self._pump_subprocess_to_ws(live))
        live.current_pump = new_pump
        live.tasks.append(new_pump)
        new_wait = asyncio.create_task(self._wait_for_exit_and_respawn(live, session_dir))
        live.current_wait = new_wait
        live.tasks.append(new_wait)
        await self._redeliver_pending_question(live)

    # --- cross-gateway claim-then-respawn takeover (wave-2F task 5) --------

    async def _takeover_foreign_session(self, chat_id: str, owner: str) -> LiveSession:
        """Take over a session another gateway's routing lease currently
        claims, when a WS connect lands on THIS gateway instead.

        Called only from ``attach()``, only when this process has no local
        ``LiveSession`` for ``chat_id`` AND ``app.chat.routing.owner_of``
        reports a DIFFERENT gateway as the current lease holder — the
        session may genuinely still be live and serving traffic over there
        (e.g. a load-balancer reroute, not necessarily a crash of the other
        gateway).

        v1 semantics, deliberately NOT live handoff: ``_resume_live`` /
        ``_resume_from_row`` only ever reconnect a runner via
        ``provider.resume()`` when THIS process itself already pushed it a
        current-protocol broker ticket (``_known_protocol_sessions`` —
        AC-G-resume-legacy); this process has never done that for a session
        it never spawned, so reconnecting to the other gateway's live runner
        would hand a `ticket_push` frame to a process that has no idea what
        to do with it. So instead of a live handoff, this destroys the old
        (still-billable) sandbox and respawns a brand new runner here,
        replaying the last few user turns over stdin so the fresh agent has
        some continuity — exactly the same ``_respawn_fresh`` replay path
        ``_resume_live``'s legacy branch and the crash-respawn loop already
        use. TRADE-OFF (documented, accepted for v1): any turn that was
        in-flight on the old gateway at the moment of takeover is lost —
        identical to what a plain process restart already costs via
        ``_resume_from_row``'s legacy branch; this makes that same gap
        reachable across gateways, not a new one.

        Lease steal mechanics: a lease actively renewed every ~60s by a
        live, reachable-from-nowhere-but-there owner never expires on its
        own, so a plain ``routing.claim_session`` (exclusive-acquire-only —
        see ``CoordinationBackend.lease_acquire``'s contract) would never
        succeed against it. ``routing.release_session`` accepts any
        holder_id string and only actually releases if it still matches the
        CURRENT holder (``CoordinationBackend.lease_release``'s contract) —
        calling it with the foreign owner's own id (obtained from
        ``owner_of``, not our own gateway id) is how this evicts them before
        claiming the now-free lease for this gateway. This is a best-effort
        v1 mechanism, not a fenced/consensus takeover: a third gateway
        stealing it in the same instant is possible and simply logged (see
        ``_claim_routing_lease``) — same "log and continue serving locally
        anyway" posture every other routing-lease helper in this class has
        had since task 1.

        Old-owner teardown is NOT this method's job — the old gateway
        notices it lost the lease on its own next reaper tick
        (``_renew_routing_leases`` → ``_teardown_lost_ownership``) and drops
        its local bookkeeping without touching the sandbox again (this
        method already destroyed it).

        Locking (Critical-1 fix): this method no longer acquires any lock
        of its own — it is only ever called from inside ``attach()`` while
        ``attach()`` already holds ``self._get_session_lock(chat_id)`` for
        the chat_id's ENTIRE decision tree (see that method's docstring).
        A prior version serialized only this method's own body via a
        narrower ``self._takeover_locks`` entry, which released the
        "decision" section (registering a state=NEW LiveSession into
        ``self._live``) before ``_respawn_fresh`` below actually finished
        spawning — long enough for a second, concurrent ``attach()`` call
        for the SAME chat_id on this gateway to read past the NEW stub as
        if no LiveSession existed at all and trigger an independent second
        spawn. Folding the lock into ``attach()`` itself (held across the
        whole call into this method) closes that window entirely: no other
        ``attach()`` call for this chat_id can even begin reading
        ``self._live`` until this one fully returns.

        Memory backend / single-process story: ``owner_of`` can never return
        anything other than ``None`` or ``this_gateway_id()`` under the
        default `memory` coordination backend (single process — see
        ``app.chat.routing``'s module docstring), so ``attach()`` never
        reaches this method there — a reconnect to the same process always
        takes the normal ACTIVE/PAUSED/resume-from-row/spawn path, unchanged
        from before this task existed.
        """
        session = self._repo.get_session(chat_id)
        if session is None:
            raise SessionNotFound(chat_id)

        await self._rebind_jobs_for_takeover(chat_id)
        current_owner = await asyncio.to_thread(routing.owner_of, chat_id)
        if current_owner is not None and current_owner != routing.this_gateway_id():
            await asyncio.to_thread(routing.release_session, chat_id, current_owner)
        cancelled_run = await self._refuse_cancelled_respawn(chat_id, sandbox_id=session.sandbox_id)
        if cancelled_run is not None:
            raise AgentRunCancelled(chat_id, cancelled_run)
        # Destroy the OLD sandbox using the DB row's refs BEFORE clearing
        # them — mirrors _resume_live's legacy branch / _resume_from_row's
        # legacy branch: skipping this leaks a billable microVM forever
        # (clear_sandbox_ref nulls sandbox_paused_at too, so the
        handoff = self._foreign_runtime_ref(session)
        if handoff is not None:
            refs_cleared = await self._handoff_from_foreign_runtime(session, previous=handoff)
        else:
            refs_cleared = await self._destroy_old_sandbox(session)
        if not refs_cleared:
            self._repo.clear_sandbox_ref(chat_id)
        # The old runner's broker tickets only ever lived in a relay
        # process this gateway just destroyed — revoke before the fresh
        # spawn mints+pushes new ones (revoke_session deletes by
        # session_id, so revoking AFTER would delete the ones we just
        # pushed).
        if not refs_cleared:
            self._revoke_native_tickets(chat_id)
        if is_action_mode_session(session):
            session_dir = self._prepare_action_session_dir(session)
        elif getattr(session, "channel_thread_id", None):
            session_dir = self._prepare_channel_session_dir(session)
        else:
            prepared_session = copy.deepcopy(session)
            session_dir = await self._run_workspace_preparation(
                session, lambda: self._prepare_user_session_dir(prepared_session, ensure=True)
            )
        live = LiveSession(
            chat_id=chat_id,
            user_email=session.user_email,
            state=SessionState.NEW,
            handle=None,
            started_at=datetime.now(UTC),
            last_activity=datetime.now(UTC),
            surface=getattr(session.surface, "value", str(session.surface)),
            sinks=[],
            session_dir=session_dir,
            agent_id=session.agent_id,
            profile=getattr(session, "profile", None),
            # From the row, like every other construction site: a taken-over
            # bound conversation keeps every per-turn gate.
            artifact_bound=is_artifact_bound(session),
            delegation_depth=self._delegation_depth_of(session),
            channel_seat=bool(getattr(session, "channel_thread_id", None)),
            sp_links_user=not getattr(session, "channel_thread_id", None),
        )
        # TEAG-214 Devin finding: see _spawn_live's identical line — a
        # takeover is by construction a session another gateway already had
        # live, so it is never genuinely "never turned".
        live.turn_id = self._last_turn_marker(chat_id)
        if not getattr(live, "channel_seat", False):
            await turn_record.on_spawn(live, session, materialized=False)
        await self._durable.adopt(live)
        self._live[chat_id] = live
        await self._claim_routing_lease(chat_id)
        # _respawn_fresh does the spawn + sandbox-ref persist + ticket
        # push + last-3-turns stdin replay + pump/wait task startup —
        # exactly what a fresh runner needs, reused verbatim rather than
        # duplicated here.
        await self._respawn_fresh(live)
        # _respawn_fresh (factored from the crash-respawn path) assumes
        # inbound_task is already running from this LiveSession's
        # original spawn — true for every OTHER caller, but this IS the
        # original spawn in this process, so start it here (mirrors the
        # tail of _spawn_live / _resume_from_row).
        live.inbound_task = asyncio.create_task(self._inbound_consumer_loop(live))
        return live

    async def _fence_lost_ownership(self, chat_id: str, live: LiveSession) -> None:
        self._durable.forget(chat_id)
        if live.handle is not None:
            with contextlib.suppress(Exception):
                await live.handle.kill(grace_sec=1.0)
        await self._teardown_lost_ownership(chat_id, live)

    async def _teardown_lost_ownership(self, chat_id: str, live: LiveSession) -> None:
        """Stop serving ``chat_id`` locally after this gateway's routing
        lease was lost to a takeover elsewhere (wave-2F task 5).

        Called from ``_renew_routing_leases`` when a lease renew fails for a
        session still in this process's ``self._live`` — the only way that
        happens is another gateway's ``_takeover_foreign_session`` stole it
        (or, under a real backend outage, ``renew_session`` degrading to
        "treat as lost" — see ``app.chat.routing``'s FLUSHALL posture; same
        safe teardown either way).

        Deliberately does NOT call ``self._provider.destroy()`` or
        ``self._repo.clear_sandbox_ref()``/``set_sandbox_paused_at()``: the
        new owner already destroyed this session's OLD sandbox and has
        since overwritten the repo row with its OWN fresh sandbox_id/
        runner_pid. Calling destroy() again would at best be a redundant
        no-op (destroying an already-gone sandbox id) and at worst
        — if sandbox ids were ever reused, which they are not, but the
        principle holds — tear down the NEW owner's live sandbox out from
        under it; clearing the repo's sandbox ref would corrupt the new
        owner's persisted state the same way. So this only ever touches
        THIS process's own bookkeeping: cancel the local pump/wait/
        inbound-consumer tasks, close any sinks still attached to this now-
        stale gateway (their client gets a clean disconnect instead of
        hanging on frames that will never arrive — this process has no way
        to forward them to the new owner), and forget the LiveSession.
        """
        self._card_inbox.cards_retired(live)
        self._live.pop(chat_id, None)
        self._drop_run_dispatch(chat_id)
        live.state = SessionState.DEAD
        self._interrupt_bound_turns(live, "gateway_handover")
        # This process is about to forget the LiveSession, and with it the
        # only handle on any turn still in flight — its span and its
        # `agent_runs` row would never be written again by anyone, since the
        # new owner builds its own. Closed before the state is dropped, and
        # named a handover rather than a failure: the turn may well be
        # continuing under the gateway that took over.
        if live.turn_in_flight:
            self._close_turn(live, {"type": "done"}, reason="gateway_handover")
        self._known_protocol_sessions.discard(chat_id)
        for t in live.tasks:
            t.cancel()
        if live.inbound_task is not None:
            live.inbound_task.cancel()
        if live.linger_task is not None and not live.linger_task.done():
            live.linger_task.cancel()
        for entry in list(live.sinks):
            self._spawn_background(self._safe_close(entry.sink))
        live.sinks = []

    async def add_sink(
        self,
        chat_id: str,
        sink,
        participant_email: str,
        *,
        replay_history: bool = True,
        ensure_live: bool = False,
    ) -> None:
        """Attach an additional output sink to a live session.

        SR-9: re-verifies that the participant is still a live (left_at IS NULL)
        member before appending; raises PermissionError otherwise so a
        post-leave join attempt is rejected at the door.

        ``replay_history`` (default True, unchanged existing behavior):
        replays persisted history to the new sink BEFORE appending it to the
        broadcast list, so a late joiner never misses in-flight frames and
        never double-receives one (replay + append are serialized here; the
        pump only ever sees the sink once it's in live.sinks). Sends
        ``ready`` last. This is what single-principal Slack cross-surface
        attach needs — Slack has no separate REST history-load step, so
        this replay is the ONLY way it ever sees prior messages.

        A caller that already loaded history through
        ``GET /sessions/{id}/messages`` before opening its socket must pass
        ``replay_history=False``, as ``attach()``'s own ``_seat_sink`` does.

        ``ensure_live`` (default False, unchanged existing behavior): when
        True, runs the same spawn/resume/take-over decision tree
        ``attach()`` uses (``_ensure_live_locked``, under the same per-
        chat_id lock) instead of requiring an already-live session. Without
        it, an add on a session that is not live is a bare 404
        (``SessionNotFound``). Slack cross-surface attach doesn't need this:
        it only ever joins a session already running for the primary
        surface.
        """
        if await self._is_channel_seat_session(chat_id):
            raise ChannelSeatRefused("channel_seat_not_attachable")
        if ensure_live:
            async with self._get_session_lock(chat_id):
                live = await self._ensure_live_locked(chat_id)
                await self._seat_participant_sink(live, sink, participant_email, replay_history=replay_history)
            return
        maybe_live = self._live.get(chat_id)
        if maybe_live is None or maybe_live.state == SessionState.DEAD:
            raise SessionNotFound(chat_id)
        await self._seat_participant_sink(maybe_live, sink, participant_email, replay_history=replay_history)

    async def _seat_participant_sink(
        self, live: LiveSession, sink, participant_email: str, *, replay_history: bool
    ) -> None:
        """The actual seating logic shared by both ``add_sink`` branches
        above — split out only so ``ensure_live=True`` can run it under the
        same lock ``_ensure_live_locked`` already holds."""
        chat_id = live.chat_id
        if replay_history:
            for msg in self._repo.list_messages(chat_id):
                await sink.send_json(
                    {
                        "type": "assistant_message" if msg.role == "assistant" else "user_msg",
                        "content": msg.content,
                        "sender_email": msg.sender_email,
                    }
                )
        # Replay the in-progress turn buffer so a mid-turn reconnect/join
        # picks up exactly the frames the runner has already emitted.
        # Snapshot first to avoid racing the pump task.
        for frame in list(live.turn_buffer):
            await sink.send_json(frame)
        if live.live_activity is not None:
            await sink.send_json(live.live_activity)
        # …and any approval card still waiting for an answer (separate
        # state: it outlives the turn it was raised in).
        await self._replay_pending_approvals_to(live, sink)
        live.sinks.append(SinkEntry(participant_email=participant_email, sink=sink))
        await self._push.sync_presence(live)
        # Sent directly to this one sink (not _broadcast), so it needs its
        # own stamp (wave-2F task 2). The history-replay frames above are
        # reconstructed from persisted chat_messages, which predates seq
        # entirely — left unstamped, per the additive/back-compat contract.
        #
        # `turn_in_flight` mirrors `_seat_sink`'s ready frame (#1973): a
        # joiner whose ticket was minted by an API-role replica with no
        # ChatManager got a `turn_in_flight: false` guess baked into the
        # ticket response, and this frame — from the process that actually
        # hosts the runner — is what corrects it (review on #2466;
        # without it a joiner reconnecting mid-answer saw no spinner/Stop
        # control).
        await sink.send_json(
            stamp_frame(chat_id, {"type": "ready", "turn_in_flight": live.turn_in_flight, "heartbeat": True})
        )
        await self._send_runtime_ready_snapshot(live, sink)
        await self._replay_admin_state_to(live, sink, participant_email)

    # Per-message and total character budgets for the restored-conversation
    # transcript. Generous enough to carry a real working session, bounded so
    # a long chat cannot blow the agent's context window before the first new
    # message. Newest messages win when the budget bites.
    _RESTORE_MSG_CHAR_CAP = 4000
    _RESTORE_TOTAL_CHAR_CAP = 24000

    def _build_restore_context(self, session: ChatSession) -> str | None:
        """The bounded restored-conversation excerpt (see ``_build_restore_bundle``)."""
        return self._build_restore_bundle(session)[0]

    def _build_restore_bundle(
        self, session: ChatSession, *, history_file: bool = True, history_path: str | None = None
    ) -> tuple[str | None, str | None]:
        msgs = list(reversed(runtime_handoff.history_messages(self._repo, session)))
        if not msgs:
            return None, None
        blocks: list[str] = []
        total = 0
        excerpt_full = False
        for msg in msgs:
            if msg.role == "user":
                from app.chat.steering_state import steering_of

                label = "User"
                if steering_of(msg) is not None:
                    label = "User update (delivered)"
            elif msg.role == "assistant":
                label = "Assistant"
            else:
                continue
            content = (msg.content or "").strip()
            if not content:
                continue
            if excerpt_full:
                continue
            if len(content) > self._RESTORE_MSG_CHAR_CAP:
                content = content[: self._RESTORE_MSG_CHAR_CAP] + "\n…[truncated]"
            block = f"**{label}:**\n{content}"
            if total + len(block) > self._RESTORE_TOTAL_CHAR_CAP and blocks:
                excerpt_full = True
                continue
            total += len(block)
            blocks.append(block)
        blocks.reverse()
        header = (
            "## Restored conversation context\n\n"
            "The sandbox for this chat was restarted; the transcript below is "
            "the persisted history of this conversation, restored for "
            "continuity. Treat it strictly as prior context — do NOT re-answer "
            "or re-execute anything in it; respond only to new messages.\n\n"
        )
        full_history = runtime_handoff.full_history_markdown(reversed(msgs)) or None
        if full_history and history_file:
            from app.chat.sandbox_staging import SANDBOX_CONTEXT_HISTORY

            path = history_path or SANDBOX_CONTEXT_HISTORY
            header += (
                "The conversation context transcript, excluding unaccepted updates, is staged at "
                f"{path}. Read it when an earlier turn matters.\n\n"
            )
        return header + "\n\n".join(blocks) + "\n", full_history

    async def _redeliver_pending_question(self, live: LiveSession) -> None:
        """Re-deliver the trailing UNANSWERED user turn to a fresh runner.

        ``send_user_message`` persists the user turn BEFORE delivering it, so
        a crash mid-turn leaves a user message with no assistant reply. The
        restored-context transcript is read-only by instruction ("respond
        only to new messages"), so without this the question would surface as
        a crash notice followed by silence (Devin review on #1030). Exactly
        ONE live turn is re-sent — and only when the last persisted message
        is an unanswered user turn; the old 3-turn replay re-answered
        already-answered questions as a side effect. Goes
        through ``_deliver_local_user_message`` (not a bare stdin write) so
        this redelivery sets ``turn_in_flight`` like any other live turn —
        without it, ``_linger_then_pause`` doesn't know a turn is in
        flight and can pause the sandbox mid-answer if the user
        disconnects while the redelivered question is still being
        answered (Devin review on #1030).

        Uses ``list_recent_messages(limit=1)`` (``ORDER BY created_at
        DESC``), NOT ``list_messages`` (``ASC LIMIT 500``) — for a chat past
        that default limit, ``msgs[-1]`` on the ASC-ordered result is the
        500th-oldest message, not the true latest turn, so this would
        either miss the real pending question or re-deliver a stale
        already-answered one (Devin review on #1030).
        """
        assert live.handle is not None
        from app.chat.steering_state import steering_of

        recent = [
            m
            for m in self._repo.list_recent_messages(live.chat_id, limit=50)
            if not str(getattr(m, "client_msg_id", None) or "").startswith("personal_agent") and steering_of(m) is None
        ]
        crashed: list[Any] = []
        for message in recent:
            if not crash_recovery.is_crash_row(message):
                break
            crashed.append(message)
        msgs = recent[len(crashed) : len(crashed) + 1]
        if not msgs or msgs[0].role != "user":
            return
        last = msgs[0]
        if last.turn_id and any(row.turn_id and row.turn_id != last.turn_id for row in crashed):
            return
        if use_pg() and last.turn_id:
            admitted = await asyncio.to_thread(chat_turns_repo().get_turn, live.chat_id, last.turn_id)
            if admitted is not None and admitted.get("admission_payload") is not None:
                self.schedule_pending_dispatch(live.chat_id)
                return
        if await self._turn_is_job_bound(live.chat_id, last.turn_id):
            logger.info(
                "session %s: pending turn %s belongs to an agent job, not redelivered", live.chat_id, last.turn_id
            )
            return
        # Reuse the persisted row's turn_id/id (#2365 review) so the
        # redelivered question joins the SAME turn as the answer that
        # follows it -- exactly like every other delivery path this PR
        # touched (the direct send, the role-split producer, the
        # interrupted _partial_save). A legacy row written before the
        # turn_id column existed, and every row on the frozen DuckDB
        # backend (which drops the column on write, A3), carries
        # turn_id=None -- _deliver_local_user_message mints a fresh one in
        # that case exactly as it always has.
        try:
            await self._deliver_local_user_message(
                live,
                last.content,
                turn_id=last.turn_id,
                message_id=last.id,
                sender_email=getattr(last, "sender_email", None),
                continuation_note=crash_recovery.continuation_note(crashed[::-1]),
            )
        except TurnAlreadySettled:
            logger.info("session %s: pending turn %s is already settled, not redelivered", live.chat_id, last.turn_id)
        except RunDispatchRefused:
            logger.info(
                "session %s: pending turn %s belongs to a cancelled run, not redelivered", live.chat_id, last.turn_id
            )
        except TimeoutError:
            logger.warning("session %s: pending turn %s not redelivered, runner not ready", live.chat_id, last.turn_id)
            if last.turn_id:
                await self._durable.settle_failed_delivery(live, last.turn_id, False)
            await self._broadcast(
                live,
                {
                    "type": "error",
                    "kind": "delivery_failed",
                    "message": DELIVERY_FAILED_AFTER_PERSIST_MESSAGE,
                    "turn_id": last.turn_id,
                    "persisted": True,
                    "persisted_message_id": last.id,
                    "client_msg_id": getattr(last, "client_msg_id", None),
                },
            )
        except CompanionTurnRefused:
            # The delivery boundary refused a companion's pending turn: the
            # reader was told on their sinks, the row stays as history, and
            # nothing re-delivers it — a refused redelivery must not become
            # a replay loop (B5b).
            logger.info("companion %s: pending turn not redelivered after respawn (access refused)", live.chat_id)

    async def _spawn_runner(self, session: ChatSession, session_dir: Path, *, refresh_standing: bool = True):
        try:
            return await self._spawn_runner_unnoted(session, session_dir, refresh_standing=refresh_standing)
        except Exception as exc:
            self._note_chat_start_failure(session.id, exc)
            raise

    async def _spawn_runner_unnoted(self, session: ChatSession, session_dir: Path, *, refresh_standing: bool = True):
        from app.auth.access import mint_session_jwt
        from app.chat.copilot_policy import (
            FAST_CONVERSATION_PROTOCOL_VERSION,
            fast_conversation_allowed,
            fast_conversation_fresh,
        )
        from app.instance_config import get_instance_brand_short

        expected_protocol = None
        if session.relay_protocol_version in (0, FAST_CONVERSATION_PROTOCOL_VERSION, 5):
            raise SessionRuntimeUnavailable("The existing fixed executor must be resumed or confirmed retired")
        if (
            getattr(self._config, "harness", "claude-code") == "copilot"
            and self._is_kai_session(session) is not True
            and session.id not in getattr(self, "_session_preview_skills", {})
            and await asyncio.to_thread(fast_conversation_allowed, session, config=self._config)
            and await asyncio.to_thread(fast_conversation_fresh, session, self._repo)
        ):
            expected_protocol = FAST_CONVERSATION_PROTOCOL_VERSION

        if (
            session.id in getattr(self, "_prewarm_fast_ids", ())
            and expected_protocol != FAST_CONVERSATION_PROTOCOL_VERSION
        ):
            raise SessionRuntimeUnavailable("Conversation preparation is no longer eligible")

        marketplace_fingerprint = None
        marketplace_identity = None
        if self._is_kai_session(session) is not True and not is_action_mode_session(session):
            marketplace_identity = await asyncio.to_thread(self._workdir_mgr.session_marketplace_identity_key, session)
            marketplace_fingerprint = await asyncio.to_thread(
                self._workdir_mgr.refresh_session_marketplace, session, session_dir
            )
        if (
            self._is_kai_session(session) is not True
            and self._outputs_restore_pending(session)
            and await asyncio.to_thread(self._restore_harvested_outputs, session, session_dir)
        ):
            runtime_handoff.mark(session.id, runtime_handoff.MARK_OUTPUTS_RESTORED)
            runtime_handoff.unmark(session.id, runtime_handoff.MARK_HANDOFF_FROM_ENGINE)
        if self._current_runtime() == "docker":
            await asyncio.to_thread(runtime_handoff.note_native_runtime_entry, session.id)
        else:
            if not runtime_handoff.runtime_state(session.id) and not runtime_handoff.is_engine_born(session.id):
                await asyncio.to_thread(runtime_handoff.note_native_runtime_entry, session.id)
            await asyncio.to_thread(runtime_handoff.note_engine_runtime_entry, session.id)
        if refresh_standing and getattr(session, "agent_id", None) and not getattr(session, "channel_thread_id", None):
            from src.standing_instructions import delivery as standing_delivery

            await asyncio.to_thread(standing_delivery.materialize, session, session_dir)

        if getattr(session, "channel_thread_id", None):
            pass
        else:
            try:
                mint_session_jwt(session.user_email, session.id)
            except ValueError:
                # User not found in DB (e.g. deleted mid-session) — non-fatal:
                # the spawn still proceeds (the ticket the runner receives
                # will simply fail to redeem at the broker, surfacing a clear
                # auth error to the user on first API call).
                logger.warning(
                    "_spawn_runner: mint_session_jwt failed for %s",
                    session.user_email,
                )
        from app.chat.llm_main import live_config

        llm_config = await asyncio.to_thread(live_config, self._config)
        env = {
            # The agnes CLI inside the sandbox reads its server URL from
            # AGNES_SERVER (cli/config.py) — the previous AGNES_API had no
            # consumer, so `agnes catalog`/`query`/… silently fell back to
            # http://localhost:8000 and could never reach the server. This
            # MUST be an address THIS provider's sandbox can reach, which is
            # not the same address for both: a docker sandbox sits on an
            # internal bridge and wants AGNES_INTERNAL_URL, the engine's
            # remote microVM wants the public SERVER_URL. Resolved per
            # provider — see agnes_server_url(). Operators running cloud chat
            # must set the one their provider needs for the data rails to work.
            "AGNES_SERVER": agnes_server_url(getattr(self._config, "provider", "")),
            "AGNES_SESSION_ID": session.id,
            "AGNES_USER_EMAIL": session.user_email,
            "AGNES_DAILY_BUDGET_USD": str(daily_spend_cap_for(self._config, session.user_email)),
            "AGNES_PER_TOOL_CALL_SECONDS": str(self._config.per_tool_call_seconds),
            "AGNES_TOOL_CALLS_PER_TURN": str(self._config.tool_calls_per_turn_budget),
            # ApprovalGate window for a pending approval_request (runner
            # denies the suspended tool call on expiry).
            "AGNES_APPROVAL_TIMEOUT_SECONDS": str(self._approval_window_seconds(session)),
            # QuestionGate window, separately: an unanswered question STOPS
            # the turn rather than denying one tool call, so it waits far
            # longer than an approval does.
            "AGNES_QUESTION_TIMEOUT_SECONDS": str(self._config.question_timeout_seconds),
            # The native runner executes as a standalone script INSIDE the
            # sandbox — a separate process/filesystem with no access to the
            # host's instance.yaml. Copy the configured brand from the HOST
            # (where it resolves correctly) so runner.py's own
            # get_instance_brand_short() call — which checks this env var
            # FIRST, before falling back to YAML/default — picks it up
            # instead of silently resolving "Agnes" for a white-labeled
            # instance's Docker-backed chats.
            "AGNES_INSTANCE_BRAND_SHORT": get_instance_brand_short(),
            # Which agent engine drives the session (app/chat/harness.py
            # seam; boot-validated against APPROVED_HARNESSES).
            "AGNES_HARNESS": getattr(self._config, "harness", "claude-code"),
            # The gate is armed on every surface now — this stays only as the
            # operator kill-switch `docs/cloud-chat.md` documents. The runner
            # reads it from its own environment, and the sandbox environment is
            # exactly this dict (the host's is not merged in), so dropping the
            # entry would have left the switch unsettable anywhere while the
            # docs still advertised it (Devin Review on #1157).
            "AGNES_APPROVALS": self._approvals_env(session),
            runner.TIMEOUT_REPLY_ENV: approval_timeout_reply(session.surface),
            # Both surviving providers own their workspace delivery
            # (syncs_workspace=True: docker bind-mounts it, the kai engine
            # fetches the tarball itself), so there is never an upload to
            # wait for. The env key stays for runner protocol compat —
            # runner.py skips the wait when it's empty.
            "AGNES_WORKSPACE_SYNC_SENTINEL": "",
            # LLM provider routing hints (chat.llm.provider: vertex). NOT
            # credentials: the runner uses them to flip the CLI into its
            # native Vertex gateway mode (skip-auth, still egressing through
            # the relay → broker), and the broker re-validates project/region
            # server-side by equality against instance config — tampering
            # with these values earns a 403, never redirected spend.
            "AGNES_LLM_PROVIDER": getattr(llm_config, "llm_provider", "anthropic"),
            "AGNES_VERTEX_PROJECT_ID": getattr(llm_config, "vertex_project_id", ""),
            "AGNES_VERTEX_REGION": getattr(llm_config, "vertex_region", ""),
            **vertex_background_env(getattr(llm_config, "llm_provider", "anthropic")),
            # Docker-provider egress policy (chat.docker_egress_mode), forwarded
            # so the runner's boot-time skill-dependency warm-up (#1977) can
            # tell there is no route to PyPI under `none` without importing
            # app.chat.config — this file runs standalone inside the sandbox.
            # Inert on kai-agent: that provider never runs runner.py at all.
            "AGNES_DOCKER_EGRESS_MODE": getattr(self._config, "docker_egress_mode", "none"),
            # No ANTHROPIC_API_KEY / AGNES_TOKEN here (chat sandbox secret
            # broker hardening, 2026-07-14): the real Anthropic key never
            # enters the sandbox env. The runner's own ``_start_relay``
            # starts an in-sandbox loopback relay and points
            # ANTHROPIC_BASE_URL/ANTHROPIC_API_KEY at it with a fixed dummy
            # value — the relay is the only thing that ever holds a real
            # credential, fed in-memory via the ``ticket_push`` stdin frame
            # this manager pushes after spawn/resume (_push_ticket_frame).
            # The same applies in vertex mode: no Google credential material
            # here either — the broker signs upstream requests server-side.
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            # ``session_dir`` is an Agnes-host-side path; it doesn't exist
            # inside the sandbox. claude-agent-sdk's inner ``claude``
            # CLI needs a writable HOME for ``~/.claude/`` config — using
            # the host path here makes the CLI hang on first config write,
            # which surfaces as ``Control request timeout: initialize``.
            # ``/home/user`` is created by the sandbox base image
            # and is writable by the in-sandbox ``user`` account.
            "HOME": "/home/user",
            "TERM": "dumb",
            "LANG": "C.UTF-8",
            "PYTHONUNBUFFERED": "1",
        }
        # Test/dev switch (the e2e stack's AGNES_E2E_FAKE_AGENT): the runner
        # reads it from its OWN environment, which is exactly this dict, so a
        # server started with it set must forward it or the sandbox runs the
        # real agent loop regardless.
        if os.environ.get("AGNES_RUNNER_FAKE_AGENT") == "1":
            env["AGNES_RUNNER_FAKE_AGENT"] = "1"
        # The in-sandbox runner is staged as a single file (present in the
        # sandbox image / staged at spawn time), so we invoke it directly as
        # a script. The legacy ``python -m app.chat.runner`` form relied on
        # the host's installed package — there is no ``app.chat.runner``
        # module inside the sandbox.
        # Agent execution profile (§E of the 2026-09-23 autonomous-coding-
        # agents design): per-agent turn cap / tool timeout into the runner
        # env, and a sandbox template for the provider. Read once, off the
        # event loop; None for an agent-less session, a session whose agent
        # has no profile, and -- silently -- the DuckDB app-state backend
        # (the table is Postgres-only). Non-strict: a failed read spawns
        # with the instance defaults rather than refusing the chat; the
        # broker's run budget re-reads strictly on every completion.
        sandbox_template: str | None = None
        step_net: dict[str, Any] | None = None
        agent_id = getattr(session, "agent_id", None)
        if agent_id:
            from app import agent_execution_policy as _exec_policy
            from src.workflows import step_network as _step_network
            from src.workflows.agent_claims import claim_from_session

            step_claim = claim_from_session(session)
            if step_claim is not None:
                step_net = _step_network.lease(
                    step_claim.network, step_claim.profile, started_at=getattr(session, "started_at", None)
                )
                env.update(_step_network.web_hosts_env(step_claim.network))
            if step_claim is not None:
                exec_profile = step_claim.profile
            else:
                exec_profile = await asyncio.to_thread(_exec_policy.load_effective_profile, agent_id)
            env.update(_exec_policy.runner_env_overrides(exec_profile))
            sandbox_template = (exec_profile or {}).get("sandbox_template")
            # Git broker (§D): tells the runner to route `https://github.com/`
            # through its relay's `/git` leg. Carries no credential — the
            # ticket arrives in the `ticket_push` frame, the token never.
            if agent_id and await asyncio.to_thread(_agent_uses_git_broker, agent_id):
                env["AGNES_GIT_BROKER"] = "1"
            if await asyncio.to_thread(knowledge_repository_sandbox.offered, session):
                env["AGNES_KNOWLEDGE_REPOSITORY"] = "1"
        from app.chat.tool_search import tool_search_enabled

        if tool_search_enabled():
            env["AGNES_TOOL_SEARCH"] = "1"
        if getattr(self._config, "harness", "claude-code") != "copilot" and self._is_kai_session(session) is not True:
            spawn_model = await asyncio.to_thread(runner_model, getattr(session, "agent_id", None))
            if spawn_model:
                env[runner.RUNNER_MODEL_ENV] = spawn_model
        if is_action_mode_session(session):
            require_enforcing_provider(self._runtime_for_session(session).provider)
            validate_action_session(session)
            env[ACTION_MODE_ENV] = "1"
            env["AGNES_FOUNDATION_MCP"] = "0"
            env.pop("AGNES_GIT_BROKER", None)
            env.pop("AGNES_KNOWLEDGE_REPOSITORY", None)
        if session_is_outside_text(session):
            env[OUTSIDE_TEXT_ENV] = "1"
            env.pop("AGNES_GIT_BROKER", None)
            env.pop("AGNES_KNOWLEDGE_REPOSITORY", None)
        if getattr(session, "channel_thread_id", None):
            env["AGNES_FOUNDATION_MCP"] = "0"
            env.pop("AGNES_GIT_BROKER", None)
            env.pop("AGNES_KNOWLEDGE_REPOSITORY", None)
        argv = ["python3", "/work/runner.py", "--session-id", session.id]
        if expected_protocol is not None:
            argv.extend(["--expected-relay-protocol", str(expected_protocol)])
        wheel_artifact = None
        if (
            env["AGNES_HARNESS"] == "copilot"
            and getattr(self._config, "provider", "") == "docker"
            and self._current_runtime() == "docker"
        ):
            from app.chat.sandbox_staging import select_agnes_wheel

            try:
                wheel_artifact = await asyncio.to_thread(select_agnes_wheel)
            except OSError:
                logger.warning("Could not select the CLI artifact before sandbox startup", exc_info=True)
            if wheel_artifact is not None and wheel_artifact.sha256:
                argv.extend(["--expected-cli-wheel-sha256", wheel_artifact.sha256])
        cli_wheel = None
        if (
            expected_protocol == FAST_CONVERSATION_PROTOCOL_VERSION
            and wheel_artifact is not None
            and wheel_artifact.sha256
            and getattr(self._runtime_for_session(session).provider, "mounts_cli_wheel", False) is True
        ):
            from app.chat.sandbox_staging import cache_agnes_wheel

            try:
                cli_wheel = await asyncio.to_thread(cache_agnes_wheel, wheel_artifact)
            except (OSError, ValueError):
                logger.warning("Could not cache the captured CLI wheel; using sandbox upload", exc_info=True)
        spawn_extra: dict[str, Any] = {"cli_wheel": cli_wheel} if cli_wheel is not None else {}
        if step_net is not None:
            spawn_extra["step_network"] = step_net
            self.__dict__.setdefault("_confined_step_chats", set()).add(session.id)
        early_admission.mark_startup("provider_spawn_begin")
        from src.computers import config as computers_config

        handle = None
        if getattr(self, "_computer_provider", None) is not None and computers_config.enabled():
            spawns = self.__dict__.setdefault("_computer_spawns", set())
            spawns.add(session.id)
            try:
                handle = (
                    None
                    if step_net is not None
                    else await self._spawn_in_computer(session, session_dir, env, argv, sandbox_template)
                )
            finally:
                spawns.discard(session.id)
        if handle is None:
            handle = await self._spawn_with_capacity_reclaim(
                workdir=session_dir, env=env, argv=argv, sandbox_template=sandbox_template, **spawn_extra
            )
        contracts = getattr(self, "_copilot_contracts", None)
        if contracts is None:
            self._copilot_contracts = contracts = {}
        contracts[session.id] = (handle.sandbox_id, handle.pid, expected_protocol)
        early_admission.mark_startup("provider_spawn_done")
        # Provider-mediated file staging — runs for EVERY provider, including
        # the ones that mount the workspace themselves.
        try:
            if marketplace_fingerprint is not None:
                await asyncio.to_thread(
                    self._workdir_mgr.save_session_marketplace_snapshot,
                    session.id,
                    handle.sandbox_id,
                    marketplace_fingerprint,
                    marketplace_identity,
                )
            early_admission.mark_startup("boot_files_begin")
            if wheel_artifact is None:
                await self._stage_boot_files(handle, session)
            else:
                await self._stage_boot_files(handle, session, wheel_artifact=wheel_artifact)
            early_admission.mark_startup("boot_files_done")
        except BaseException:
            with contextlib.suppress(Exception):
                await handle.kill()
            raise
        if getattr(self._config, "harness", "claude-code") == "copilot":
            logger.info(
                "copilot_boot_files_staged_v1 %s",
                json.dumps(
                    {
                        "chat_id": session.id,
                        "sandbox_id": handle.sandbox_id,
                        "runner_pid": handle.pid,
                        "owner_generation": self._durable._owned.get(session.id),
                        "monotonic_ns": time.monotonic_ns(),
                    },
                    separators=(",", ":"),
                ),
            )
        return handle

    async def _spawn_in_computer(self, session: ChatSession, session_dir: Path, env, argv, sandbox_template):
        from src.computers.errors import ComputerError
        from src.computers.runner_client import ComputersRunnerUnavailable

        try:
            computer = await self._with_runner_retries(
                session, lambda: self._computer_for_session(session, raise_resolver_errors=True)
            )
        except ComputerError as exc:
            raise await self._computer_start_failed(session, None, exc.code) from exc
        provider = self._computer_provider
        if computer is None or provider is None:
            return None
        if await asyncio.to_thread(self._workdir_mgr.computer_plugin_clear_required, session.id):
            await self._clear_plugins_on_computer(session, computer)
            await asyncio.to_thread(self._workdir_mgr.computer_plugin_clear_done, session.id)
        extra = {"sandbox_template": sandbox_template} if sandbox_template else {}
        server_url = agnes_server_url()
        browser = await asyncio.to_thread(computer_browser_env, computer, getattr(session, "agent_id", None))
        if session_is_outside_text(session):
            browser = {}
        browser_missing = False
        if browser:
            from src.computers.screens import image_has_browser

            browser_missing = await asyncio.to_thread(image_has_browser, computer) is False
            if browser_missing:
                browser = {}
        try:
            handle = await self._with_runner_retries(
                session,
                lambda: provider.spawn(
                    workdir=session_dir,
                    env={**env, "AGNES_SERVER": server_url, **browser},
                    argv=argv,
                    computer=computer,
                    **extra,
                ),
            )
        except (ComputersRunnerUnavailable, ComputerError) as exc:
            code = getattr(exc, "code", "computers_runner_unavailable")
            raise await self._computer_start_failed(session, computer["id"], code) from exc
        from app.chat.workspace_prompt import computer_rail

        self._computer_notices[session.id] = computer_rail(
            server_url,
            browser=bool(browser),
            computer_id=browser.get("AGNES_COMPUTER_ID"),
            logins=bool(browser.get("AGNES_COMPUTER_LOGINS")),
            browser_missing=browser_missing,
        )
        if browser.get("AGNES_COMPUTER_LOGINS"):
            self._login_scrub_computers[session.id] = computer["id"]
        return handle

    async def _computer_for_session(self, session: ChatSession, *, raise_resolver_errors: bool = False) -> dict | None:
        if (
            self._computer_provider is None
            or getattr(session, "channel_thread_id", None)
            or is_action_mode_session(session)
            or session_is_outside_text(session)
            or self._current_runtime() != "docker"
        ):
            return None
        from src.computers import service as computers_service
        from src.computers.errors import ComputerError

        def lookup() -> dict | None:
            from src.repositories import users_repo

            user = users_repo().get_by_email(session.user_email)
            if not user:
                return None
            return computers_service.computer_for_run(self._load_agent_row(session.agent_id, session), user["id"])

        try:
            return await asyncio.to_thread(lookup)
        except ComputerError:
            if raise_resolver_errors:
                raise
            logger.warning("computer lookup failed for %s", session.id, exc_info=True)
        except Exception as exc:
            logger.warning("computer lookup failed for %s; using the docker sandbox", session.id, exc_info=True)
            if raise_resolver_errors:
                raise ComputerError(500, "computer_lookup_failed", "The computer could not be looked up.") from exc
        return None

    async def _with_runner_retries(self, session: ChatSession, step):
        from src.computers.errors import ComputerError
        from src.computers.runner_client import ComputersRunnerUnavailable

        attempt = 0
        while True:
            try:
                return await step()
            except (ComputersRunnerUnavailable, ComputerError) as exc:
                code = getattr(exc, "code", "computers_runner_unavailable")
                if code != "computers_runner_unavailable" or attempt >= len(_COMPUTER_RUNNER_RETRY_DELAYS):
                    raise
                logger.warning("computer runner unreachable for %s; retrying", session.id)
                await asyncio.sleep(_COMPUTER_RUNNER_RETRY_DELAYS[attempt])
                attempt += 1

    async def _computer_start_failed(
        self, session: ChatSession, computer_id: str | None, code: str
    ) -> ComputerStartFailed:
        from src.computers.service import start_failure_message

        logger.warning("computer unavailable for %s (%s); the turn cannot run", session.id, code)

        def record() -> None:
            from src.repositories import users_repo

            try:
                user = users_repo().get_by_email(session.user_email)
            except Exception:
                logger.warning("could not resolve the audit actor for computer.start_failed", exc_info=True)
                user = None
            log_safe(
                user_id=user["id"] if user else session.user_email,
                action="computer.start_failed",
                params={"session_id": session.id, "computer_id": computer_id, "reason": code},
            )

        await asyncio.to_thread(record)
        return ComputerStartFailed(session.id, code, await asyncio.to_thread(start_failure_message, code))

    def _file_stager(self, handle):
        """An ``async (path, data) -> None`` staging callable for ``handle``,
        or ``None`` when this provider cannot stage files.

        Capability is declared by an async ``stage_file`` on the provider
        (the docker provider writes through the apps-runner sidecar). The
        ``iscoroutinefunction`` check —
        rather than a bare ``getattr`` — is what makes a duck-typed test double
        (whose every attribute exists and is truthy) opt out cleanly.
        """
        stage = getattr(self._provider_for_reference(getattr(handle, "sandbox_id", None)), "stage_file", None)
        if not inspect.iscoroutinefunction(stage):
            return None

        async def _stage(path: str, data) -> None:
            await stage(handle, path, data)

        return _stage

    async def _stage_boot_files(self, handle, session: ChatSession, *, wheel_artifact=None) -> None:
        stage = self._file_stager(handle)
        if stage is None:
            return
        from app.chat.sandbox_staging import SANDBOX_CONTEXT_HISTORY, SANDBOX_CONTEXT_RESTORE, stage_agnes_wheel

        try:
            boot_dir = getattr(handle, "boot_dir", None)
            context_md, history_md = self._build_restore_bundle(
                session, history_path=f"{boot_dir}/agnes-history.md" if isinstance(boot_dir, str) else None
            )
            if context_md:
                await stage(SANDBOX_CONTEXT_RESTORE, context_md)
            if history_md:
                await stage(SANDBOX_CONTEXT_HISTORY, history_md)
        except Exception as exc:
            raise SessionRuntimeInfrastructureFailure(
                "Conversation history could not be restored; retry the conversation"
            ) from exc
        try:
            await stage_agnes_wheel(
                stage,
                artifact=wheel_artifact,
                mounted=getattr(handle, "mounted_cli_wheel", None) if wheel_artifact is not None else None,
            )
        except Exception:
            logger.exception(
                "agnes wheel upload failed; `agnes` CLI will be absent in sandbox for session %s",
                session.id,
            )

    def _approvals_env(self, session: ChatSession) -> str:
        """``AGNES_APPROVALS`` for this session's runner: the operator
        kill-switch ``chat.approvals_enabled``, for every session alike.

        A conversation about an artifact honours it too (#2983): with the
        switch off the runner's gate DENIES every gated tool instantly — it
        never runs one unasked — so forcing cards back on there would turn
        an operator's block into a prompt. What such a conversation adds is
        stricter still, and lives elsewhere: no "Allow for session"
        (``deliver_approval_decision``) and no standing unattended approval
        (``_auto_allow_if_approved``). ``session`` stays in the signature
        for that reason: the answer is per session, even though today it is
        the same for all."""
        del session
        return "on" if self._config.approvals_enabled else "off"

    def _is_artifact_conversation(self, chat_id: str) -> bool:
        """Whether ``chat_id`` runs under an artifact profile — from the live
        entry when this process hosts it, else from the row. ``True`` on a
        lookup failure: the only caller downgrades ``allow_session`` to
        ``allow``, which is always safe."""
        live = self._live.get(chat_id)
        if live is not None:
            return is_artifact_profile(live.profile)
        try:
            row = self._repo.get_session(chat_id)
        except Exception:
            logger.warning("approval decision for %s: session lookup failed; not remembering", chat_id, exc_info=True)
            return True
        return is_artifact_profile(getattr(row, "profile", None))

    def _provider_resume_env(self, session: ChatSession) -> dict:
        """The env a provider's ``resume()`` receives: session identity plus
        the operator knobs a rebuilt handle must not lose.

        The engine provider reads all four (identity to re-mint its session
        JWT, ``AGNES_APPROVALS``/``AGNES_APPROVAL_TIMEOUT_SECONDS``/
        ``AGNES_QUESTION_TIMEOUT_SECONDS`` to keep the
        approvals kill-switch and card label sticky across pause/resume —
        identity alone silently flipped approvals back ON after any resume);
        the sandbox providers ignore env on resume.

        """
        from app.instance_config import get_instance_brand_short

        return {
            "AGNES_SESSION_ID": session.id,
            "AGNES_USER_EMAIL": session.user_email,
            "AGNES_APPROVAL_TIMEOUT_SECONDS": str(self._approval_window_seconds(session)),
            "AGNES_QUESTION_TIMEOUT_SECONDS": str(self._config.question_timeout_seconds),
            # See ``_spawn_runner``'s env dict — same reason: the native
            # runner has no host-side access to instance.yaml, so the brand
            # is resolved here and forwarded.
            "AGNES_INSTANCE_BRAND_SHORT": get_instance_brand_short(),
            "AGNES_APPROVALS": self._approvals_env(session),
            runner.TIMEOUT_REPLY_ENV: approval_timeout_reply(session.surface),
        }

    def _revoke_native_tickets(self, chat_id: str) -> None:
        """``revoke_session``, skipped for a provider that owns its own
        credential lifecycle.

        The scope-blind sweep and ``_push_ticket_frame`` are a PAIR on the
        native paths — revoke, then immediately re-mint. For an engine-backed
        session (``provides_own_credentials``) the mint half is a no-op, so an
        unguarded sweep is pure loss: it deletes the engine's live per-turn
        ``llm``/``kai_mcp`` tickets mid-answer (a resume during an in-flight
        turn 401s it dead) and nothing re-mints until the engine's next turn.
        The long-lived ``kai_session`` credential was already sweep-exempt;
        this extends the same reasoning to the per-turn scopes, which are the
        engine's to mint and expire (1 h TTL). Same literal-True rule as the
        push guard — a MagicMock provider must not flip this off.
        """
        if self._is_kai_session(chat_id) is True:
            return
        ticket_repo().revoke_session(chat_id)

    async def _push_ticket_frame(self, live: LiveSession) -> None:
        handle = live.handle
        generation = live.runner_generation
        async with live._stdin_lock, live.runner_protocol_lock:
            if handle is None or live.handle is not handle or live.runner_generation != generation or live.fenced:
                raise SessionRuntimeUnavailable("The runner changed before it received its tickets")
            await self._push_runner_ticket_frame(live, handle)

    async def _push_runner_ticket_frame(self, live: LiveSession, handle: SandboxHandle) -> None:
        from app.chat.critical_threads import critical_thread

        row = await asyncio.to_thread(self._repo.get_session, live.chat_id)
        if live.expected_runner_protocol == 5 or (row is not None and row.relay_protocol_version == 5):
            raise SessionRuntimeUnavailable("Historical Copilot gateway execution requires verified retirement")
        if (
            row is not None
            and row.relay_protocol_version in (0, 4)
            and (self._is_kai_session(live) is True or getattr(self._config, "harness", "claude-code") != "copilot")
        ):
            raise SessionRuntimeUnavailable("The conversation's fixed executor cannot change providers")
        # `is True`, not truthiness — the same duck-typed-double rule as
        # _file_stager's iscoroutinefunction check: a MagicMock provider's
        # every attribute exists and is truthy, and this must not flip the
        # native ticket push off for such doubles.
        if self._is_kai_session(live) is True:
            # Engine-backed sessions (app/chat/kai_engine_provider.py): the
            # handle authenticates with the session JWT it mints itself, and
            # the engine mints its own per-turn egress tickets at
            # /api/kai/tickets — the native scopes below would be live
            self._known_protocol_sessions.add(live.chat_id)
            return
        from app.chat.copilot_policy import FAST_CONVERSATION_PROTOCOL_VERSION

        contract = getattr(self, "_copilot_contracts", {}).get(live.chat_id)
        expected = contract[2] if contract and contract[:2] == (handle.sandbox_id, handle.pid) else None
        fixed = expected == FAST_CONVERSATION_PROTOCOL_VERSION or (
            row is not None and row.relay_protocol_version in (0, FAST_CONVERSATION_PROTOCOL_VERSION)
        )
        if fixed:
            live.expected_runner_protocol = FAST_CONVERSATION_PROTOCOL_VERSION
            live.fixed_credentials_ready.clear()
            await self._copilot_live_policy(live, require_confirmed=False)
        if live.fenced:
            raise SessionRuntimeUnavailable("The runner changed before it received its tickets")
        pending = fixed and (row is None or row.relay_protocol_version != FAST_CONVERSATION_PROTOCOL_VERSION)
        if pending:
            frame = await critical_thread(self._mint_fixed_runner_tickets, live, handle, pending=True)
            if frame is None:
                raise SessionRuntimeUnavailable("The pending runner no longer owns its tickets")
        else:
            frame = await critical_thread(self._mint_native_ticket_frame, live, fixed=fixed)
        if live.fenced:
            raise SessionRuntimeUnavailable("The runner changed before it received its tickets")
        handle.stdin.write((json.dumps(frame) + "\n").encode())
        await handle.stdin.drain()
        if pending:
            return
        if fixed and "model" in frame:
            live.ticket_refresh_at = time.monotonic() + _COPILOT_TICKET_REFRESH_SECONDS
            live.fixed_credentials_ready.set()
        self._known_protocol_sessions.add(live.chat_id)

    @staticmethod
    def _native_ticket_scopes(live: LiveSession, *, fixed: bool) -> dict[str, str]:
        from app.chat.copilot_policy import FAST_CONVERSATION_SCOPE

        scopes = {"main": "main"}
        if getattr(live, "channel_seat", False):
            return scopes
        scopes["mcp"] = "mcp"
        if is_action_mode_session(live):
            return scopes
        scopes["data_apps"] = "data_apps"
        if fixed:
            scopes["model"] = FAST_CONVERSATION_SCOPE
        scopes["foundation_mcp"] = "foundation_mcp"
        agent_id = getattr(live, "agent_id", None)
        if agent_id and _agent_uses_git_broker(agent_id):
            scopes["git"] = "git"
        return scopes

    def _mint_native_ticket_frame(self, live: LiveSession, *, fixed: bool) -> dict[str, str]:
        scopes = self._native_ticket_scopes(live, fixed=fixed)
        repo = ticket_repo()
        return {"type": "ticket_push", **{key: repo.mint(live.chat_id, scope) for key, scope in scopes.items()}}

    def _can_refresh_copilot_tickets(self, live: LiveSession) -> bool:
        return (
            self._live.get(live.chat_id) is live
            and not self._shutting_down
            and live.state in (SessionState.ACTIVE, SessionState.IDLE)
            and not live.fenced
            and not live.quiescing
            and not live.cancel_event.is_set()
            and live.fixed_credentials_ready.is_set()
            and live.ticket_refresh_at is not None
            and time.monotonic() >= live.ticket_refresh_at
        )

    def _schedule_copilot_ticket_refresh(self, live: LiveSession) -> None:
        if live.ticket_refresh_at is None or not self._can_refresh_copilot_tickets(live):
            return
        name = "copilot-ticket-renewal"
        if any(task.get_name() == name and not task.done() for task in live.tasks):
            return
        generation = live.runner_generation

        async def renew() -> None:
            async with self._ticket_renewal_slots:
                if live.runner_generation == generation and self._can_refresh_copilot_tickets(live):
                    await self._refresh_copilot_tickets(live)

        task = asyncio.create_task(renew(), name=name)
        live.tasks.append(task)
        task.add_done_callback(live.tasks.remove)

    def _mint_fixed_runner_tickets(
        self, live: LiveSession, handle: SandboxHandle, *, pending: bool
    ) -> dict[str, str] | None:
        from app.chat.copilot_policy import (
            FAST_CONVERSATION_PROTOCOL_VERSION,
            FAST_CONVERSATION_SCOPE,
            fast_conversation_allowed,
        )

        generation = live.owner_generation
        if generation is None or not fast_conversation_allowed(
            self._repo.get_session(live.chat_id), config=self._config
        ):
            return None
        scopes = {"model": FAST_CONVERSATION_SCOPE} if pending else self._native_ticket_scopes(live, fixed=True)
        expected = (handle.sandbox_id, handle.pid, 0 if pending else FAST_CONVERSATION_PROTOCOL_VERSION)
        claim = self._repo.hold_runner_owner(
            live.chat_id,
            owner_gateway=routing.this_gateway_id(),
            owner_generation=generation,
        )
        if claim is None:
            return None
        try:
            tickets = claim.issue_tickets(live.chat_id, expected, scopes, replace=pending)
        finally:
            claim.release()
        if tickets is None:
            return None
        if pending:
            return {"type": "ticket_push", "main": "", "mcp": "", **tickets}
        return {"type": "ticket_push", **tickets}

    async def _refresh_copilot_tickets(self, live: LiveSession) -> None:
        from app.chat.critical_threads import critical_thread

        try:
            async with asyncio.timeout(_STDIN_DELIVERY_TIMEOUT_S), live._stdin_lock, live.runner_protocol_lock:
                handle = live.handle
                generation = live.owner_generation
                if not self._can_refresh_copilot_tickets(live) or handle is None or generation is None:
                    return
                frame = await critical_thread(self._mint_fixed_runner_tickets, live, handle, pending=False)
                if frame is None:
                    return
                await self._copilot_live_policy(live)
                if (
                    live.handle is not handle
                    or live.owner_generation != generation
                    or not self._can_refresh_copilot_tickets(live)
                ):
                    return
                handle.stdin.write((json.dumps(frame) + "\n").encode())
                await handle.stdin.drain()
                live.ticket_refresh_at = time.monotonic() + _COPILOT_TICKET_REFRESH_SECONDS
        except Exception:
            logger.warning("Copilot ticket renewal failed for %s", live.chat_id, exc_info=True)

    async def _push_respawned_runner_tickets(self, live: LiveSession) -> bool:
        try:
            await self._push_ticket_frame(live)
        except Exception:
            logger.warning(
                "session %s: the replacement runner did not take its tickets; its exit watcher stays on",
                live.chat_id,
                exc_info=True,
            )
            return False
        return True

    async def _copilot_live_policy(self, live: LiveSession, *, require_confirmed: bool = True) -> dict[str, Any]:
        from app.chat.copilot_policy import (
            FAST_CONVERSATION_MODEL_POLICY,
            FAST_CONVERSATION_PROTOCOL_VERSION,
            fast_conversation_allowed,
        )

        row = await asyncio.to_thread(self._repo.get_session, live.chat_id)
        if live.expected_runner_protocol == 5 or (row is not None and row.relay_protocol_version == 5):
            raise SessionRuntimeUnavailable("Historical Copilot gateway execution requires verified retirement")
        fixed = live.expected_runner_protocol == FAST_CONVERSATION_PROTOCOL_VERSION or (
            row is not None and row.relay_protocol_version in (0, FAST_CONVERSATION_PROTOCOL_VERSION)
        )
        if fixed:
            owner = await asyncio.to_thread(chat_turns_repo().get_owner, live.chat_id)
            if (
                row is None
                or live.fenced
                or live.handle is None
                or (row.sandbox_id, row.runner_pid) != (live.handle.sandbox_id, live.handle.pid)
                or (require_confirmed and row.relay_protocol_version != FAST_CONVERSATION_PROTOCOL_VERSION)
                or owner is None
                or owner.get("owner_gateway") != routing.this_gateway_id()
                or owner.get("generation") != live.owner_generation
                or owner.get("lease_live") is not True
                or owner.get("quiesce_generation") is not None
                or not await asyncio.to_thread(fast_conversation_allowed, row, config=self._config)
            ):
                raise SessionRuntimeUnavailable("The conversation's fixed executor authority is unavailable")
        policy = await asyncio.to_thread(
            copilot_runner_policy, live.agent_id, surface=live.surface, session_id=live.chat_id, config=self._config
        )
        if live.surface == Surface.API.value:
            from app.chat.copilot_background_runs import worker_binding

            background = await asyncio.to_thread(worker_binding, live.chat_id)
            if background is not None:
                if live.turn_id is not None:
                    live.copilot_routed_turns.add(live.turn_id)
                self._ensure_background_deadline(live, background)
        if fixed:
            policy.pop("copilot_routing", None)
            policy.pop("copilot_wire", None)
            policy.update(FAST_CONVERSATION_MODEL_POLICY.as_dict())
            policy["copilot_fast_conversation"] = True
            from app.chat.copilot_background_runs import enabled

            if await asyncio.to_thread(enabled):
                policy["copilot_background_runs"] = True
        elif live.surface == Surface.WEB.value and row is not None:
            from app.chat.copilot_background_runs import enabled
            from app.chat.copilot_policy import background_parent_allowed

            if await asyncio.to_thread(enabled, self._config) and await asyncio.to_thread(
                background_parent_allowed, row, config=self._config
            ):
                policy["copilot_background_runs"] = True
        return policy

    async def _pump_subprocess_to_ws(self, live: LiveSession) -> None:
        assert live.handle is not None
        try:
            await self._pump_frames(live)
        finally:
            # The pump leaving — EOF from a dead sandbox, a cancel on
            # respawn or teardown — means no further tool_result will ever
            # pair with a call still in flight; record those attempts now.
            self._flush_pending_tool_audits(live)

    async def _handle_run_end_frame(self, live: LiveSession, frame: dict) -> None:
        turn_id = frame.get("turn_id")
        run_id = live.run_bindings.get(turn_id) if isinstance(turn_id, str) else None
        frame["sandbox_restarts"] = live.turn_sandbox_restarts.get(turn_id, 0) if isinstance(turn_id, str) else 0
        try:
            outcome = await asyncio.to_thread(record_turn_end_frame, live.chat_id, run_id, frame)
            logger.debug("run end frame for session %s turn %s: %s", live.chat_id, turn_id, outcome)
        except Exception:
            logger.warning("run end frame failed for session %s (non-fatal)", live.chat_id, exc_info=True)
        if frame.get("type") == "run_end" and isinstance(turn_id, str):
            live.run_bindings.pop(turn_id, None)
            live.turn_sandbox_restarts.pop(turn_id, None)

    async def _confirm_runner_ready(
        self, live: LiveSession, handle: SandboxHandle, generation: int, frame: dict
    ) -> bool:
        if live.expected_runner_protocol == 5:
            return False
        timing_origin = time.monotonic_ns() if live.expected_runner_protocol == 4 else None
        timing_points: list[tuple[str, int]] = []
        owner_generation = live.owner_generation

        def mark_readiness(stage: str, *, emit: bool = False) -> None:
            if timing_origin is None:
                return
            if len(timing_points) < 32:
                timing_points.append((stage, time.monotonic_ns()))
            if emit:
                with contextlib.suppress(Exception):
                    logger.info(
                        "chat_timing_v1 %s",
                        json.dumps(
                            {
                                "kind": "copilot_runner_ready",
                                "chat_id": live.chat_id,
                                "runner_generation": generation,
                                "owner_generation": owner_generation,
                                "origin_ns": timing_origin,
                                "points_ms": [
                                    (phase, round((at - timing_origin) / 1_000_000, 3)) for phase, at in timing_points
                                ],
                            },
                            separators=(",", ":"),
                        ),
                    )

        mark_readiness("confirm_enter")
        async with live.runner_protocol_lock:
            mark_readiness("initial_protocol_lock_acquired")
            if live.fenced or live.handle is not handle or live.runner_generation != generation:
                return False
            live.confirmed_runtime = None
            live.routing_ready.clear()
        version = frame.pop("relay_protocol_version", None)
        harness = frame.pop("harness", None)
        from src.agent_runs import coerce_copilot_diagnostics

        diagnostics = coerce_copilot_diagnostics(frame.pop("copilot_diagnostics", None))
        diagnostics = (
            {
                key: value
                for key, value in diagnostics.items()
                if key
                in {
                    "runner_origin_ns",
                    "runner_pid",
                    "wheel_wait_ms",
                    "wheel_install_ms",
                    "relay_start_ms",
                    "workspace_wait_ms",
                    "runner_ready_ms",
                }
            }
            if harness == "copilot" and diagnostics is not None
            else None
        )
        from app.chat.copilot_policy import FAST_CONVERSATION_PROTOCOL_VERSION, selected_copilot
        from app.chat.copilot_routing import readiness_key
        from app.chat.critical_threads import critical_thread
        from app.chat.types import COPILOT_ROUTING_PROTOCOL_VERSION

        if (
            isinstance(version, bool)
            or not isinstance(version, int)
            or version
            not in (
                RELAY_PROTOCOL_VERSION,
                COPILOT_ROUTING_PROTOCOL_VERSION,
                FAST_CONVERSATION_PROTOCOL_VERSION,
            )
        ):
            return False
        fixed = live.expected_runner_protocol == FAST_CONVERSATION_PROTOCOL_VERSION
        selected = selected_copilot(self._config)
        if (
            (version == FAST_CONVERSATION_PROTOCOL_VERSION) != fixed
            or (
                version in (COPILOT_ROUTING_PROTOCOL_VERSION, FAST_CONVERSATION_PROTOCOL_VERSION)
                and harness != "copilot"
            )
            or (selected and harness != "copilot")
        ):
            return False
        attesting_routing = version == COPILOT_ROUTING_PROTOCOL_VERSION
        mark_readiness("protocol_confirmation_lock_wait")
        async with live.runner_protocol_lock:
            mark_readiness("protocol_confirmation_lock_acquired")
            if live.fenced or live.handle is not handle or live.runner_generation != generation:
                return False
            try:
                mark_readiness("protocol_db_begin")
                confirmed = await critical_thread(
                    self._repo.confirm_runner_protocol,
                    live.chat_id,
                    sandbox_id=handle.sandbox_id,
                    runner_pid=handle.pid,
                    version=RELAY_PROTOCOL_VERSION if attesting_routing else version,
                    owner_gateway=routing.this_gateway_id() if live.owner_generation is not None else None,
                    owner_generation=live.owner_generation,
                    **({"require_not_quiescing": True} if fixed or (selected and owner_generation is not None) else {}),
                )
            except Exception:
                logger.warning("Runner protocol confirmation unavailable for %s", live.chat_id, exc_info=True)
                return False
            mark_readiness("protocol_db_complete")
            if not confirmed:
                return False
            if attesting_routing:
                committed = await critical_thread(
                    log_safe,
                    action="copilot.runtime_ready",
                    resource="chat:" + live.chat_id,
                    correlation_id=readiness_key(
                        routing.this_gateway_id() if live.owner_generation is not None else None, live.owner_generation
                    ),
                    client_kind="system",
                    result="success",
                    params={
                        "schema_version": 1,
                        "harness": harness,
                        "protocol_version": version,
                        "sandbox_id": handle.sandbox_id,
                        "runner_pid": handle.pid,
                        "runner_generation": generation,
                        "owner_gateway": routing.this_gateway_id() if live.owner_generation is not None else None,
                        "owner_generation": live.owner_generation,
                        **({"copilot_diagnostics": diagnostics} if diagnostics is not None else {}),
                    },
                )
                if not committed or live.fenced or live.handle is not handle or live.runner_generation != generation:
                    return False
                try:
                    published = await critical_thread(
                        self._repo.confirm_runner_protocol,
                        live.chat_id,
                        sandbox_id=handle.sandbox_id,
                        runner_pid=handle.pid,
                        version=version,
                        owner_gateway=routing.this_gateway_id() if live.owner_generation is not None else None,
                        owner_generation=live.owner_generation,
                        **({"require_not_quiescing": True} if selected and owner_generation is not None else {}),
                    )
                except Exception:
                    logger.warning("Copilot capability publication unavailable for %s", live.chat_id, exc_info=True)
                    return False
                if not published:
                    return False
            if (
                live.fenced
                or live.handle is not handle
                or live.runner_generation != generation
                or live.owner_generation != owner_generation
            ):
                return False
            if harness == "copilot":
                container_id = getattr(handle, "container_id", None)
                live.confirmed_runtime = (
                    handle,
                    generation,
                    owner_generation,
                    version,
                    container_id
                    if isinstance(container_id, str) and re.fullmatch(r"[0-9a-f]{64}", container_id)
                    else None,
                )
                if attesting_routing:
                    live.routing_ready.set()
            prepare = live.copilot_preparation_allowed
            live.copilot_preparation_allowed = False
        if fixed:
            mark_readiness("full_ticket_push_begin")
            try:
                await self._push_ticket_frame(live)
            except SessionRuntimeUnavailable:
                logger.info("%s no longer qualifies for its fast executor; the next turn replaces it", live.chat_id)
                mark_readiness("full_ticket_push_refused", emit=True)
                return True
            mark_readiness("full_ticket_push_complete", emit=True)
        if (
            not prepare
            or harness != "copilot"
            or getattr(self._config, "harness", "claude-code") != "copilot"
            or self._is_kai_session(live) is True
            or live.surface != Surface.WEB.value
        ):
            mark_readiness("prepare_skipped", emit=True)
            return True
        try:
            mark_readiness("prepare_policy_begin")
            policy = await self._copilot_live_policy(live)
            mark_readiness("prepare_policy_complete")
            async with live._stdin_lock, live.runner_protocol_lock:
                mark_readiness("prepare_locks_acquired")
                if live.fenced or live.handle is not handle or live.runner_generation != generation:
                    return False
                if live.turns_undone:
                    return True
                mark_readiness("prepare_write")
                handle.stdin.write((json.dumps({"type": "copilot_prepare", **policy}) + "\n").encode())
                await handle.stdin.drain()
                mark_readiness("prepare_drained")
        except Exception:
            mark_readiness("prepare_failed")
            logger.warning("Idle Copilot preparation unavailable for %s", live.chat_id, exc_info=True)
        finally:
            mark_readiness("prepare_finished", emit=True)
        return True

    async def _scrub_saved_logins(self, chat_id: str, frame: dict) -> dict:
        from src.computers import logins

        computer_id = self._login_scrub_computers.get(chat_id)
        if not computer_id:
            return frame
        now = time.monotonic()
        cached = self._login_scrub_cache.get(computer_id)
        if cached is None or now - cached[0] > _LOGIN_SCRUB_CACHE_SECONDS:
            try:
                values = await asyncio.to_thread(logins.scrub_values, computer_id)
            except Exception:
                logger.warning("saved logins: could not read the values to hide for %s", computer_id, exc_info=True)
                if cached is None:
                    return logins.blank_data(frame)
                values = cached[1]
            else:
                self._login_scrub_cache[computer_id] = (now, values)
        else:
            values = cached[1]
        return logins.scrub_data(frame, values) if values else frame

    def _stamp_assistant_sources(self, live: LiveSession, frame: dict) -> tuple[list[Any], list[Any]]:
        prior_tool_calls: list[Any] = []
        prior_tool_results: list[Any] = []
        recent_messages = self._repo.list_recent_messages(live.chat_id)
        prior_parts: list[Any] = strip_prior_parts(recent_messages)
        for earlier_message in reversed(recent_messages):
            extend_tool_history(earlier_message, prior_tool_calls, prior_tool_results)
        frame["sources"] = sources_verdict(
            frame.get("content", "") or "",
            prior_tool_calls + (frame.get("tool_calls") or []),
            prior_tool_results + (parts_to_tool_results(frame.get("parts")) or []),
            chat_id=live.chat_id,
        ).to_dict()
        attach_card(frame["sources"], frame.get("content", "") or "")
        attach_cant_help(frame["sources"], frame.get("content", "") or "")
        return recent_messages, prior_parts

    def _stamp_assistant_artifacts(
        self,
        live: LiveSession,
        frame: dict,
        owner: dict | None,
        recent_messages: list[Any],
        prior_parts: list[Any],
    ) -> None:
        if declares_records(frame["sources"]):
            self._attach_record_sources(live, frame["sources"])
        turn_parts = frame.get("parts")
        subject_ref = None
        session_row = None
        frame["artifacts"] = []
        with derivation_guard(live.chat_id, "live frame", sources=frame["sources"]):
            if live.profile in (ARTIFACT_COMPANION_SLUG, ARTIFACT_DISCUSS_SLUG):
                session_row = self._repo.get_session(live.chat_id)
                subject_ref = getattr(session_row, "profile_subject_id", None)
            turn_user_text = _turn_user_text(recent_messages, _executing_turn_id(live))
            if (
                subject_ref
                or grounded_target_of(turn_user_text) is not None
                or declares_artifacts(frame["sources"])
                or has_artifact_uses(turn_parts)
                or any(has_artifact_uses(p) for p in prior_parts)
            ):
                if owner is None:
                    owner = users_repo().get_by_email(live.user_email)
                if session_row is None:
                    session_row = self._repo.get_session(live.chat_id)
                identity: Any = content_principal(session_row, owner) if owner else None
                if identity is not None:
                    cache = ArtifactResolver(identity)
                    attach_artifact_sources(
                        frame["sources"],
                        turn_parts,
                        identity,
                        cache=cache,
                        user_text=turn_user_text,
                        prior_parts=prior_parts,
                        content=frame.get("content"),
                        subject_ref=subject_ref,
                    )
                    frame["artifacts"] = conversation_artifacts(
                        [*prior_parts, turn_parts], identity, subject_ref=subject_ref, cache=cache
                    )
                else:
                    drop_artifact_claims(frame["sources"])

    async def _stamp_assistant_frame(self, live: LiveSession, frame: dict) -> None:
        frame["parts"] = build_message_parts(live.turn_buffer)
        frame["tool_calls"] = parts_to_tool_calls(frame["parts"])
        try:
            recent_messages, prior_parts = await asyncio.to_thread(self._stamp_assistant_sources, live, frame)
        except Exception:
            logger.warning(
                "assistant frame sources failed for chat %s; sending the answer unstamped", live.chat_id, exc_info=True
            )
            frame.pop("sources", None)
            frame["artifacts"] = []
            return
        owner: dict | None = None
        try:
            if any(c.get("kind") == "document" for c in frame["sources"].get("claims", [])):
                owner = await _resolve_document_links_off_loop(frame["sources"], live.user_email)
        except Exception:
            logger.warning(
                "assistant frame document links failed for chat %s; sending the answer without links",
                live.chat_id,
                exc_info=True,
            )
        try:
            await asyncio.to_thread(self._stamp_assistant_artifacts, live, frame, owner, recent_messages, prior_parts)
        except Exception:
            logger.warning(
                "assistant frame artifact stamping failed for chat %s; dropping artifact and record claims",
                live.chat_id,
                exc_info=True,
            )
            _drop_unresolved_claims(frame["sources"])
            frame["artifacts"] = []

    async def _pump_frames(self, live: LiveSession) -> None:
        assert live.handle is not None
        handle = live.handle
        generation = live.runner_generation
        while True:
            line = await handle.stdout.readline()
            if not line:
                return
            try:
                frame = json.loads(line)
            except json.JSONDecodeError:
                continue
            if live.handle is not handle or live.runner_generation != generation:
                return
            exception_type = frame.pop("exception_type", None)
            if frame.get("type") == "error" and frame.get("kind") == "runner_exception":
                self._log_runner_exception_type(live, exception_type)
            if live.chat_id in self._login_scrub_computers and frame.get("type") in _LOGIN_SCRUBBED_FRAMES:
                frame = await self._scrub_saved_logins(live.chat_id, frame)
            if frame.get("type") == "runner_ready":
                confirmed = await self._confirm_runner_ready(live, handle, generation, frame)
                from app.chat.copilot_policy import selected_copilot

                if not confirmed and selected_copilot(self._config):
                    continue
                if live.fenced or live.handle is not handle or live.runner_generation != generation:
                    return
                self.schedule_pending_dispatch(live.chat_id)
            if frame.get("type") == "steer_result":
                await self._broadcast_steering_result(live, frame)
                continue
            if frame.get("type") in _RUN_END_FRAME_TYPES:
                await self._handle_run_end_frame(live, frame)
                continue
            if frame.get("type") == "tool_denied":
                self._audit_tool_denied(live, frame)
                continue
            if frame.get("type") == "done" and await self._durable.route_late_done(
                live, frame, self._done_completion(frame, live)
            ):
                continue
            # Arrival mark for the chat.tool_call duration fallback — taken
            # before the fan-out below, so a slow sink on THIS frame never
            # reads as tool time (the producers' own ``emitted_at`` stamps
            # are preferred; see _audit_tool_call_finished).
            arrived = time.perf_counter()
            live.last_activity = datetime.now(UTC)
            if frame.get("type") == "continue_attachment_delivery":
                text = str(frame.get("text") or "")
                if text:
                    sender = live.user_email
                    try:
                        await self._enforce_sender_limits(sender, live.chat_id, live, text=text)
                    except Exception:
                        logger.warning(
                            "kai engine: chunked-delivery continuation for %s refused by sender limits, "
                            "stopping the chain",
                            live.chat_id,
                            exc_info=True,
                        )
                    else:
                        try:
                            await self._deliver_local_user_message(live, text, sender_email=sender)
                        except Exception:
                            logger.warning(
                                "kai engine: could not queue a chunked-delivery continuation for %s",
                                live.chat_id,
                                exc_info=True,
                            )
                continue
            if frame.get("type") == "approval_request" and frame.pop("shadowed", None):
                live.approvals_shadowed = True
            if frame.get("type") in ("tool_call", "approval_request"):
                # A secret argument (a link password) is blanked on EVERY
                # frame that carries the call's arguments, before anything
                # fans out or is persisted: the tool row, the approval card,
                # the pending replay, AG-UI and the Slack nudge (TEAG-374).
                # A pure name lookup — no I/O on the loop.
                approval_actions.mask_secret_arguments(
                    frame,
                    approval_preview.bare_tool_name(
                        frame.get("tool"),
                        engine=self._is_kai_session(live) is True,
                    ),
                )
            if frame.get("type") == "approval_request" and is_action_mode_session(live):
                if not await self._admit_action_approval(live, frame):
                    continue
            if frame.get("type") in ("approval_request", "question_request"):
                # Stamped BEFORE the fan-out so every sink sees the same
                # envelope (frame_seq contract) and a push-only sink can tell
                # whether someone is already looking at a card: the Slack
                # bridge posts its "answer this on the web" nudge only when
                # nobody is. Question cards ride the same capability flag as
                # approval cards (``supports_approvals``): both are the same
                # kind of interactive web card, so a sink that can draw one
                # can draw the other.
                frame["attended"] = _approval_attended(live)
            if frame.get("type") == "approval_request" and is_artifact_profile(live.profile):
                # No "Allow for session" in a conversation about an artifact
                # (#2983): `deliver_approval_decision` honours it as a
                # one-off allow there, so the card must not offer it. Said
                # ON THE FRAME — the one thing every client that draws the
                # card holds, however it opened the session (a /chat deep
                # link to a companion has no listing row to read) — and
                # before the fan-out, so the pending registry a reconnect
                # replays carries it too.
                frame["allow_session"] = False
            if frame.get("type") == "approval_request":
                if not await self._admit_slack_post_approval(live, frame):
                    continue
                await self._mark_critical(live, frame)
            if frame.get("type") == "approval_request" and await self._allow_without_prompt(live, frame):
                continue
            if frame.get("type") == "approval_resolved" and frame.get("request_id") in live.prompt_free_approvals:
                live.prompt_free_approvals.discard(frame.get("request_id"))
                if frame.get("decision") in ("allow", "allow_session"):
                    continue
            if frame.get("type") == "approval_request" and frame.get("durable") and self._streams_turns(live):
                frame["timeout_seconds"] = int(self._config.approval_timeout_seconds)
            if frame.get("type") == "approval_request":
                engine = self._is_kai_session(live) is True
                plain_arguments = approval_plain.arguments_for_sentence(frame)
                if not approval_preview.previewable_name(frame.get("tool"), engine=engine):
                    # Not a previewed write: no identity lookups at all (two
                    # thread hops before the card is even registered — pure
                    # cost on every Bash approval, and enough under CI load
                    # to stall a waiting test). Just drop the raw arguments.
                    frame.pop("arguments", None)
                else:
                    try:
                        principal = await asyncio.to_thread(
                            lambda: approval_preview.lookup_principal(
                                self._repo.get_session(live.chat_id), live.user_email
                            )
                        )
                        await asyncio.to_thread(
                            approval_preview.attach_artifact_preview, frame, principal, engine=engine
                        )
                    except Exception:
                        logger.warning("approval preview failed for session %s", live.chat_id, exc_info=True)
                        frame.pop("arguments", None)
                if approval_plain.enabled():
                    try:
                        if str(frame.get("tool") or "").startswith("mcp__"):
                            await asyncio.to_thread(
                                approval_plain.attach_plain_preview, frame, plain_arguments, engine=engine
                            )
                        else:
                            approval_plain.attach_plain_preview(frame, plain_arguments, engine=engine)
                    except Exception:
                        logger.warning("plain approval sentence failed for session %s", live.chat_id, exc_info=True)
            if frame.get("type") == "confirmation_required":
                # Same "is a human actually watching" question as the
                # approval/question gate above: the runner's tool-budget note
                # only reaches anyone through `chat.js` rendering a visible
                # system note, so a session whose only sink is a bot/relay
                # (Slack, or any other non-websocket surface) would otherwise
                # park forever waiting on a "continue" nobody knows to send.
                # Stamped BEFORE the fan-out for the same reason as above —
                # every sink sees the same envelope — so a push-only sink
                # (the Slack bridge) can decide whether to post its own
                # actionable nudge.
                frame["attended"] = _approval_attended(live)
                # Registered as pending BEFORE the fan-out too, not after
                # (review on #2460): `_broadcast` below can await a
                # slow sink for a while, and in that window a user message
                # arriving through a *different* task (the WS/Slack inbound
                # handler) reaches `_deliver_local_user_message`, which
                # un-parks the runner and clears `pending_confirmation`.
                # Registering only after the fan-out finished would let that
                # already-resolved stall get written back afterwards — the
                # correction block below double-checks
                # ``live.pending_confirmation is frame`` for the same race.
                live.pending_confirmation = frame
            if frame.get("type") == "assistant_message":
                await self._stamp_assistant_frame(live, frame)
            # REGISTER BEFORE PUBLISH (Devin review round 3). A card becomes
            # answerable the instant the fan-out below hands it to a sink, and
            # the answer routes refuse an id this registry does not hold — so
            # recording it after the fan-out (as this used to) gave a fast
            # client a window in which its perfectly good answer came back
            # `unknown_request`. The resolution/pop side stays below the
            # fan-out, where it belongs: a card must not stop being answerable
            # before its resolution has been published.
            ftype = frame.get("type")
            card_raised_at = datetime.now(UTC)
            if ftype in ("approval_request", "question_request"):
                rid = frame.get("request_id")
                if rid:
                    pending = live.pending_approvals if ftype == "approval_request" else live.pending_questions
                    pending[rid] = frame
                    self._card_facts.card_opening(live.chat_id, frame, card_raised_at)
            if ftype == "tool_call":
                await self._taint_on_call(live, frame)
            if ftype == "tool_call" and live.unpaired_approvals:
                _apply_unpaired_approval(live.unpaired_approvals, frame)
                apply_held_action(live.unpaired_timeout_actions, frame)
            if ftype == "tool_result":
                plain_refused_result(live.turn_buffer, frame)
            if ftype == "done":
                frame["completion"] = self._done_completion(frame, live)
                await asyncio.to_thread(critical_actions.revoke_person_ok, live.chat_id, str(_executing_turn_id(live)))
            self._observe_turn_start_latency(live, frame, arrived)
            await self._broadcast(live, frame)
            # Accumulate in-flight turn frames for mid-turn replay and partial
            # save. tool_result MUST ride along: a reconnect mid-turn replays
            # this buffer, and tool_calls replayed without their results left
            # every tool block stuck on "running…" after a refresh. Approval
            # frames ride too so a refresh mid-approval re-renders the pending
            # card (request + any resolution, reconciled client-side by
            # request_id).
            if ftype == "activity":
                live.live_activity = frame
            elif ftype in _ACTIVITY_RETIRING_FRAME_TYPES:
                live.live_activity = None
            if ftype in ("token", "tool_call", "tool_result"):
                live.turn_buffer.append(frame)
            elif ftype == "follow_up_taken":
                live.turn_buffer[:] = [f for f in live.turn_buffer if f.get("type") != "token"]
            elif ftype == "approval_resolved":
                retired_request = live.pending_approvals.pop(frame.get("request_id"), None)
                live.slack_post_approvals.pop(str(frame.get("request_id") or ""), None)
                live.critical_consents.discard(frame.get("request_id"))
                live.sharing_approvals.discard(frame.get("request_id"))
                if frame.get("request_id") in live.critical_approvals:
                    live.critical_approvals.discard(frame.get("request_id"))
                    if frame.get("decision") not in ("allow", "allow_session"):
                        await asyncio.to_thread(
                            critical_actions.revoke_person_ok, live.chat_id, str(_executing_turn_id(live))
                        )
                if is_action_mode_session(live) and frame.get("request_id"):
                    await asyncio.to_thread(
                        action_dispatch.note_runner_resolution,
                        live.chat_id,
                        str(frame["request_id"]),
                        str(frame.get("decision") or ""),
                    )
                if not _record_approval_on_tool_call(live.turn_buffer, frame):
                    _hold_unpaired_approval(live.unpaired_approvals, frame)
                stamp_action(live.turn_buffer, frame, retired_request, live.unpaired_timeout_actions)
                if frame.get("decision") == runner.UNATTENDED:
                    # `_resolve_if_unattended` denied this on behalf of an
                    # owner who was never asked — see that method's
                    # docstring. Counted here, at the one seam every
                    # `approval_resolved` frame passes through regardless of
                    # which provider (native runner or kai engine) raised
                    # it, rather than at the two `_resolve_if_unattended`
                    # call sites, so a future third caller inherits the
                    # bookkeeping for free.
                    live.turn_unattended_denials += 1
                    if live.turn_unattended_denied_tool is None:
                        tool = retired_request.get("tool") if retired_request else None
                        live.turn_unattended_denied_tool = str(tool) if tool else "unknown_tool"
            elif ftype == "question_resolved":
                live.pending_questions.pop(frame.get("request_id"), None)
            elif ftype == "error":
                if frame.get("kind") == "approval_not_delivered" and frame.get("request_id"):
                    self._card_answers.reopen(live.chat_id, str(frame["request_id"]))
                # The turn span's status (spec 3.2). The KIND only — an error
                # message can quote a model, a file or a user.
                live.turn_error_kind = str(frame.get("kind") or "error")
                live.turn_error_message = str(frame.get("message") or live.turn_error_kind)
                if live.turn_error_kind == "human_input_timeout":
                    # QuestionGate/ApprovalGate's own graceful timeout just
                    # interrupted this turn (runner.py / kai_engine_provider.py)
                    # — no ``assistant_message`` follows (the turn produced no
                    # answer), so without this write the notice above is the
                    # ONLY place it ever existed: broadcast live, replayed to a
                    # reconnect inside the bounded window (app/chat/replay.py),
                    # and gone for good past it. A user who actually walked
                    # away for the timeout's whole duration — the case this
                    # exists for — reloads onto raw tool-call JSON and no
                    # explanation (#2834 / TEAG-215). Persisted the instant the
                    # frame lands rather than waiting for ``done``, so a
                    # teardown racing the very next frame still leaves the row
                    # behind (``_partial_save`` would otherwise find no pending
                    # card left to notice, since the resolution already ran).
                    #
                    # The flag is set ONLY on a genuine write: a failed
                    # attempt (swallowed inside `_persist_interrupted_message`
                    # as best-effort) must not tell a `kill()` racing in right
                    # after that this turn already has a durable row — that
                    # would make `_partial_save` skip its own persist and
                    # leave the turn with none at all.
                    #
                    # AND only when the stop actually landed (`resumable`
                    # true): a failed stop means the engine may keep working
                    # and still produce a real answer, whose later
                    # ``assistant_message`` must persist normally rather than
                    # being deduplicated against a turn that never actually
                    # ended — that answer disappearing behind the stop-failed
                    # notice would be a worse bug than the duplicate row this
                    # flag exists to prevent.
                    notice_frames = len(live.turn_buffer)
                    persisted = await self._persist_interrupted_message(
                        live, reason="human_input_timeout", content=live.turn_error_message
                    )
                    if persisted and frame.get("resumable"):
                        live.turn_interrupted_notice_persisted = True
                        live.turn_interrupted_notice_frames = notice_frames
            elif ftype == "confirmation_required":
                # The turn is parked on the tool-call budget, not finished —
                # but when it does end, "budget" is the honest label for why.
                self._note_turn_outcome(live, "budget")
            elif ftype == "cancelled":
                # Ordinarily broadcast by ``cancel()`` rather than emitted by
                # the runner; handled here too so a runner that announces its
                # own cancellation is labelled the same way.
                self._note_turn_outcome(live, "cancelled")
            elif ftype == "turn_merged":
                self._note_turn_outcome(live, "cancelled")
            if ftype in ("approval_request", "question_request", "confirmation_required"):
                # `attended` is stamped BEFORE the fan-out (the frame_seq
                # contract wants one envelope for every sink), but _broadcast
                # is also where a dead sink is discovered: a browser that
                # dropped without a clean close — sleeping laptop, lost mobile
                # network — is still in live.sinks at stamp time, so the
                # request went out marked attended, the Slack nudge stayed
                # quiet, and the very same fan-out then pruned the sink. The
                # command stalled for the full timeout with nothing said
                # anywhere. Re-derive afterwards and correct the record
                # (Devin Review on #1157; extended to the tool-call-budget
                # stall, which has no request_id to key a pending dict by —
                # `live.pending_confirmation` was registered as this same
                # frame object above, before the fan-out, so mutating it
                # here is enough — on review on #2460).
                #
                # `live.pending_confirmation is not frame` catches a second,
                # narrower #2460 race for confirmation_required specifically:
                # the fan-out just awaited above can take long enough for a
                # user message arriving on a different task to reach
                # `_deliver_local_user_message` and clear (resolve) this
                # exact stall WHILE this broadcast was still in flight for a
                # slow sink. Correcting or renudging a THIS-frame that the
                # session has already moved past would tell someone to
                # "continue" a turn that already has.
                stale_confirmation = ftype == "confirmation_required" and live.pending_confirmation is not frame
                if not stale_confirmation and frame.get("attended") and not _approval_attended(live):
                    frame["attended"] = False
                    rid = frame.get("request_id")
                    if rid:
                        pending = live.pending_approvals if ftype == "approval_request" else live.pending_questions
                        pending[rid] = frame
                    for entry in list(live.sinks):
                        poster = getattr(entry.sink, _CARD_POSTER_ATTR[ftype], None)
                        if poster is not None:
                            with contextlib.suppress(Exception):
                                await poster(frame)
                resolved = False
                if ftype != "confirmation_required" and not frame.get("attended"):
                    resolved = await self._resolve_if_unattended(live, frame)
                if ftype == "approval_request" and frame.get("durable") and not resolved:
                    if self._streams_turns(live):
                        self._spawn_background(self._expire_unparked(live, str(frame.get("request_id") or "")))
                    else:
                        self._park_approval(live, frame)
            if ftype in ("approval_request", "question_request"):
                card_recipient = self._turn_actor_email(live, live.turn_sender_email)
                self._push.card_pending(live, frame, card_recipient)
                self._card_inbox.card_pending(live, frame, card_recipient)
                self._card_facts.card_raised(live.chat_id, frame, card_raised_at)
            if ftype == "assistant_message":
                interrupted_reason = frame.get("interrupted_reason")
                if isinstance(interrupted_reason, str) and interrupted_reason:
                    if interrupted_reason == "stopped_by_user":
                        if live.turn_in_flight:
                            self._note_turn_outcome(live, "cancelled")
                    else:
                        live.turn_error_kind = interrupted_reason
                        live.turn_error_message = str(frame.get("interrupted_message") or interrupted_reason)
                    frame["tool_calls"] = [
                        {"interrupted": True, "reason": interrupted_reason},
                        *(frame.get("tool_calls") or []),
                    ]
                elif live.turn_error_kind and live.turn_error_kind not in _UNPERSISTED_TURN_ERRORS:
                    interrupted_reason = TURN_FAILED_REASON
                    frame["tool_calls"] = [
                        {
                            "interrupted": True,
                            "reason": TURN_FAILED_REASON,
                            "error_kind": live.turn_error_kind,
                            "error_message": live.turn_error_message or live.turn_error_kind,
                        },
                        *(frame.get("tool_calls") or []),
                    ]
                # Broker-observed usage: drain once per turn, hydrate a
                # usage-less frame BEFORE persist so chat_messages, the
                # daily counters and usage_turns all see one set of numbers.
                # ALWAYS drained here, even when the persisted row below is
                # skipped: `_hydrate_frame_usage` is the ONLY place the
                # broker's per-turn counters are drained, and its own
                # docstring calls the drain "ALWAYS (destructively)" —
                # leaving it undrained for this turn would silently hand its
                # real spend to whatever the user's NEXT turn hydrates.
                await asyncio.to_thread(self._hydrate_frame_usage, live, frame)
                turn_spend = frame_spend_usd(frame)
                live.turn_last_assistant = {
                    "tokens_in": frame.get("tokens_in"),
                    "tokens_out": frame.get("tokens_out"),
                    "model": frame.get("model"),
                }
                if live.turn_interrupted_notice_persisted:
                    # The `human_input_timeout` handler above already wrote
                    # this turn's durable notice row the instant the engine's
                    # graceful stop landed — this frame carries no real
                    # content of its own (kai_engine_provider._finish_turn
                    # still emits it, now unconditionally, so usage keeps
                    # draining through the branch below). Persisting it too
                    # would put a second, near-empty assistant row next to
                    # the notice the user already sees.
                    self._capture_bound_turn_end(live, _executing_turn_id(live))
                elif (
                    interrupted_reason == "stopped_by_user"
                    and not str(frame.get("content") or "").strip()
                    and not self._durable.tracks(live, _executing_turn_id(live))
                    and self._agent_job_turns.get(live.chat_id, _executing_turn_id(live)) is None
                ):
                    pass
                elif (
                    self._persist_bound_answer(live, {**frame, "spend_usd": turn_spend}, _executing_turn_id(live))
                    is agent_job_turns.BoundWrite.UNBOUND
                ):
                    await self._append_assistant(
                        live,
                        interrupted_reason=interrupted_reason
                        if isinstance(interrupted_reason, str) and interrupted_reason
                        else None,
                        content=frame.get("content", ""),
                        tool_calls=frame.get("tool_calls"),
                        parts=frame.get("parts"),
                        tokens_in=frame.get("tokens_in"),
                        tokens_out=frame.get("tokens_out"),
                        cache_read_tokens=frame.get("cache_read_tokens"),
                        cache_creation_tokens=frame.get("cache_creation_tokens"),
                        llm_calls=frame.get("llm_calls"),
                        llm_duration_ms=frame.get("llm_duration_ms"),
                        llm_ttfb_ms=frame.get("llm_ttfb_ms"),
                        model=frame.get("model"),
                        spend_usd=turn_spend,
                        # The turn that produced the answer, which is not the
                        # last delivered one when a message waits behind it.
                        turn_id=_executing_turn_id(live),
                    )
                self._record_daily_spend(live.user_email, turn_spend)
                self._record_turn_usage(live, frame)
                self._flush_pending_tool_audits(live)
                # ...and close the turn's span with the same figures, so the
                # trace and the usage row price one turn identically.
                self._close_turn(live, frame)
                live.turn_buffer.clear()
                live.live_activity = None
                live.unpaired_approvals.clear()
                live.unpaired_timeout_actions.clear()
                if live.turn_in_flight:
                    self._note_turn_outcome(live, "error" if live.turn_error_kind else "completed")
                live.turn_in_flight = False
                live.turn_interrupted_notice_persisted = False
                # Auto-title backstop: the primary trigger is the first
                # user message (``_deliver_local_user_message``); the first
                # assistant_message re-arms it for a session whose title
                # task never landed (a restart cancelled it mid-flight, or
                # the user row was not yet visible when it ran). We check
                # the per-session flag (not just the persisted title) so two
                # rapid-fire assistant frames during crash-respawn replay
                # don't both fire the call.
                if not live.auto_title_started:
                    self._retry_auto_title_if_untitled(live)
            elif ftype == "done":
                # The executing turn is over; the next queued one (if any)
                # starts now, with its own delegation budget.
                finished_turn_id = _executing_turn_id(live)
                if finished_turn_id in live.copilot_routed_turns:
                    await asyncio.to_thread(self._hydrate_frame_usage, live, frame)
                await self._persist_turn_failure(live, finished_turn_id)
                answered_turn = bool(live.turns_undone)
                self._capture_bound_turn_end(live, finished_turn_id)
                self._record_turn_completion(live, finished_turn_id, frame.get("completion"), answered_turn)
                await self._durable.on_done(live, finished_turn_id, self._done_completion(frame, live))
                if live.turns_undone:
                    live.turns_undone.popleft()
                    live.delegated_this_turn = False
                publish_executing_turn(live.chat_id, live.turns_undone[0] if live.turns_undone else None)
                if live.turns_undone and live.surface == Surface.WEB.value:
                    await self._broadcast(live, {"type": "follow_up_taken", "turn_ids": [live.turns_undone[0]]})
                self._flush_pending_tool_audits(live)
                # Closes a turn that ended without an assistant frame (a
                # cancelled or errored turn); a no-op after one.
                self._close_turn(live, frame, turn_id=finished_turn_id)
                live.turn_buffer.clear()
                live.live_activity = None
                live.unpaired_approvals.clear()
                live.unpaired_timeout_actions.clear()
                if live.turn_in_flight:
                    self._note_turn_outcome(live, "error" if live.turn_error_kind else "completed")
                self._record_answer_ended(live, finished_turn_id)
                live.turn_in_flight = False
                if live.expected_runner_protocol in (4, 5) or early_admission.enabled(self._config):
                    self.schedule_pending_dispatch(live.chat_id)
                live.turn_interrupted_notice_persisted = False
                # #2268: copy this turn's deliverables OUT of the sandbox
                # while it is still there. Best-effort and off this task —
                # see _schedule_artifact_harvest.
                self._schedule_artifact_harvest(live, finished_turn_id)
                self._schedule_bound_outcome(live.chat_id, finished_turn_id)
                self._schedule_fast_path(live)
                if live.turns_undone:
                    next_turn_id = live.turns_undone[0]
                    deferred = live.deferred_turn_opens.pop(next_turn_id, None)
                    if deferred is not None:
                        next_message_id, next_prompt, next_sender_email = deferred
                        live.turn_id = next_turn_id
                        live.turn_tool_calls = 0
                        live.turn_tool_spans = {}
                        live.turn_error_kind = None
                        live.turn_error_message = None
                        live.turn_unattended_denials = 0
                        live.turn_unattended_denied_tool = None
                        live.last_turn_outcome = None
                        self._open_turn(
                            live, message_id=next_message_id, prompt=next_prompt, sender_email=next_sender_email
                        )
                        live.turn_in_flight = True
                        live.turn_started_mono = time.monotonic()
            if ftype == "tool_call":
                self._audit_tool_call_started(live, frame, arrived)
                self._open_tool_span(live, frame)
            elif ftype == "tool_result":
                self._close_tool_span(live, frame)
                await self._note_step_runner_refusal(live, frame)
                self._audit_tool_call_finished(live, frame, arrived)
            if ftype in _STATUS_FRAME_TYPES:
                # One publish point for the whole frame taxonomy, AFTER every
                # branch above has settled the session's state — the change
                # detection inside makes the `assistant_message` + `done`
                # pair (both of which end the same turn) exactly one idle
                # frame, and makes a no-op frame free.
                self._publish_status(live)

    async def _taint_on_call(self, live: LiveSession, frame: dict) -> None:
        from app.chat import outside_observer
        from app.chat.outside_content import BASH_TOOLS, FETCH_TOOLS, canonical_tool_name

        if live.surface != Surface.WEB.value:
            return
        tool = canonical_tool_name(str(frame.get("tool") or ""), wire="openai")
        if tool not in BASH_TOOLS and tool not in FETCH_TOOLS:
            return
        args = frame.get("args")
        turn_id = _executing_turn_id(live)
        outside_observer.begin_pending_call(live.chat_id)
        try:
            await asyncio.to_thread(
                outside_observer.taint_for_call, live.chat_id, turn_id, tool, args if isinstance(args, dict) else {}
            )
        except Exception:
            logger.warning("outside content taint for a call was not recorded for %s", live.chat_id, exc_info=True)
        finally:
            outside_observer.end_pending_call(live.chat_id)

    # ------------------------------------------------------------------
    # chat.tool_call audit — one row per call, timed call → result
    # ------------------------------------------------------------------

    def _audit_tool_call_started(self, live: LiveSession, frame: dict, arrived: float) -> None:
        """Hold a ``tool_call`` frame's audit row until its result arrives.

        The row used to be written right here, before the tool had run, so
        its ``duration_ms`` was always NULL and the observability KPIs could
        say nothing about how long chat tools take. Both frame producers
        (``app/chat/runner.py``, ``app/chat/kai_engine_provider.py``) stamp
        ``tool_use_id`` on the call AND on its ``tool_result``, so the pair
        is correlated on it and ``_audit_tool_call_finished`` writes the row
        with the duration — an approval wait included, which is the latency
        the user actually sat through. A frame with no pairing id cannot be
        matched to a result and is written at once, exactly as before,
        rather than given an invented duration. ``params`` is unchanged:
        identifiers and an argument hash, never the arguments.

        ``arrived`` is this frame's ``perf_counter`` at decode time — the
        fallback clock; the producers' own ``emitted_at`` stamps are what
        the duration is normally taken from (see the sibling below).
        """
        details = {"session_id": live.chat_id, "tool": frame.get("tool")}
        args_hash = _private_safe_args_hash(frame)
        if args_hash is not None:
            details["args_hash"] = args_hash
        tool_use_id = str(frame.get("tool_use_id") or "")
        if not tool_use_id:
            # Explicit None: nothing was measured, and the repository must
            # not autofill a request age this pump task may have inherited.
            self._write_audit_off_loop(
                user_email=live.user_email, action="chat.tool_call", details=details, duration_ms=None
            )
            return
        live.pending_tool_audits[tool_use_id] = (arrived, _producer_stamp(frame), details)

    async def _note_step_runner_refusal(self, live: LiveSession, frame: dict) -> None:
        from src.agent_action_policy import is_workflow_step_session
        from src.workflows import step_network
        from src.workflows.agent_claims import note_step_refusal

        if not frame.get("is_error") or not is_workflow_step_session(live):
            return
        pending = live.pending_tool_audits.get(str(frame.get("tool_use_id") or ""))
        tool = str(pending[2].get("tool") or "") if pending else str(frame.get("tool") or "")
        if tool == step_network.WEB_TOOL:
            if step_network.REFUSAL_MARK in str(frame.get("result") or ""):
                await asyncio.to_thread(note_step_refusal, live.chat_id, step_network.REFUSAL_CODE, tool)
            return
        if tool.startswith("mcp__agnes__"):
            return
        await asyncio.to_thread(note_step_refusal, live.chat_id, "runner_confinement", tool or None)

    def _audit_tool_call_finished(self, live: LiveSession, frame: dict, arrived: float) -> None:
        """Write the paired ``chat.tool_call`` row for a ``tool_result``,
        with the measured duration and the result frame's own verdict.

        The duration is the difference between the two frames' ``emitted_at``
        stamps when both carry one — the producer's own monotonic clock,
        read where the frames are born, so nothing that happens on the way
        here counts: this pump is one sequential loop, and a slow sink on
        the call frame delays even READING the result frame, which no
        manager-side clock can tell apart from tool time. Without a stamp on
        both sides (an older producer, or a stamp on only one of them — a
        stamp is only comparable with one from the same clock) it falls back
        to the frames' arrival at the pump, taken before each fan-out.
        """
        pending = live.pending_tool_audits.pop(str(frame.get("tool_use_id") or ""), None)
        if pending is None:
            return  # no call on record for this result (unpaired producer)
        call_arrived, call_stamp, details = pending
        result_stamp = _producer_stamp(frame)
        if call_stamp is not None and result_stamp is not None and result_stamp >= call_stamp:
            duration_ms = int((result_stamp - call_stamp) * 1000)
        else:
            duration_ms = int((arrived - call_arrived) * 1000)
        self._write_audit_off_loop(
            user_email=live.user_email,
            action="chat.tool_call",
            details=details,
            duration_ms=duration_ms,
            result="error" if frame.get("is_error") else "success",
        )

    def _audit_tool_denied(self, live: LiveSession, frame: dict) -> None:
        from app.chat.types import COPILOT_TOOL_DENIAL_FRAMES_PER_TURN, COPILOT_TOOL_DENIAL_REASONS
        from app.switches import switch_value

        turn_id = frame.get("turn_id")
        if not isinstance(turn_id, str) or not (
            turn_id == live.turn_id or turn_id in live.turns_undone or turn_id in live.run_bindings
        ):
            turn_id = None
        counts = live.tool_denials_by_turn
        count = counts.pop(turn_id, 0) + 1
        counts[turn_id] = count
        if len(counts) > _RUN_BINDINGS_MAX:
            counts.pop(next(iter(counts)))
        if count > COPILOT_TOOL_DENIAL_FRAMES_PER_TURN or not switch_value("copilot_conversations"):
            return
        tool = frame.get("tool")
        reason = frame.get("reason")
        self._write_audit_off_loop(
            writer=_write_tool_denied_audit,
            user_email=live.user_email,
            action="chat.tool_denied",
            details={
                "session_id": live.chat_id,
                "run_id": live.run_bindings.get(turn_id) if turn_id else None,
                "turn_id": turn_id,
                "tool": tool if isinstance(tool, str) and _DENIED_TOOL_NAME.fullmatch(tool) else "other",
                "reason": reason if reason in COPILOT_TOOL_DENIAL_REASONS else "other",
            },
            duration_ms=None,
            result="denied",
        )

    def _write_audit_off_loop(self, writer: Callable[..., None] | None = None, **kwargs: Any) -> None:
        writer = writer or write_audit
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            writer(**kwargs)
            return
        task = loop.create_task(asyncio.to_thread(writer, **kwargs))
        self._audit_writes.add(task)
        task.add_done_callback(self._audit_writes.discard)

    def _flush_pending_tool_audits(self, live: LiveSession) -> None:
        """Record every call still awaiting a result — without a duration.

        Runs when a turn ends (``assistant_message`` / ``done``), on a forced
        kill, and when the pump exits: the attempt stays in the trail even
        when the sandbox died mid-tool, and a NULL duration says honestly
        that nobody measured one.
        """
        if not live.pending_tool_audits:
            return
        for _arrived, _stamp, details in live.pending_tool_audits.values():
            # ``duration_ms=None`` on purpose (a real NULL, never the
            # autofill): this task may have been created inside the HTTP
            # request that spawned the session, and an unfinished call
            # flushed later must not be stamped with that request's age.
            write_audit(user_email=live.user_email, action="chat.tool_call", details=details, duration_ms=None)
        live.pending_tool_audits.clear()

    # ------------------------------------------------------------------
    # Turn-end artifact harvest (#2268)
    # ------------------------------------------------------------------

    def _schedule_artifact_harvest(self, live: LiveSession, turn_id: str | None = None) -> None:
        """Fire this turn's artifact harvest as a background task.

        OFF the pump task on purpose: the pump is what drains the runner's
        stdout, and the harvest reads files back out of the sandbox (for an
        engine-backed session, over HTTP). Awaiting a multi-megabyte
        deliverable inline would park every subsequent frame behind a file
        download.

        One harvest per session at a time, never two concurrently: both would
        list the same directory before either had written its rows, see no
        existing ``object_key``, and insert a duplicate artifact for every
        file. A turn ending while the previous harvest still runs is
        therefore deferred rather than run — but NOT dropped: that in-flight
        harvest started before this turn's files existed and cannot see them,
        so it is re-run once when it finishes. Deferrals collapse (a flag,
        not a queue), so a chatty session can never build a backlog.
        """
        if getattr(live, "channel_seat", False):
            return
        if self._shutting_down:
            # Nothing new once the drain is armed. Checked separately from the
            # closed-set below because `kill()` DISCARDS a session's flag as it
            # tears it down — during a drain that is exactly the session whose
            # `done` must not start a harvest against a sandbox going away
            # (Devin review round 8).
            logger.info("artifact harvest for %s skipped — the manager is shutting down", live.chat_id)
            return
        if live.chat_id in self._harvest_closed:
            # The session is being deleted; its final harvest is the delete
            # path's own, which runs before the sandbox goes away.
            return
        existing = self._harvest_tasks.get(live.chat_id)
        if existing is not None and not existing.done():
            self._harvest_rerun.add(live.chat_id)
            self._harvest_rerun_turn_ids[live.chat_id] = turn_id
            return
        task = asyncio.create_task(self._harvest_turn_artifacts(live, turn_id))
        self._harvest_tasks[live.chat_id] = task

        def _forget(done_task: asyncio.Task, chat_id: str = live.chat_id) -> None:
            # Identity-checked: a later turn may already have registered a
            # newer task under this chat_id.
            if self._harvest_tasks.get(chat_id) is done_task:
                self._harvest_tasks.pop(chat_id, None)
            if chat_id in self._harvest_rerun:
                self._harvest_rerun.discard(chat_id)
                self._schedule_artifact_harvest(live, self._harvest_rerun_turn_ids.pop(chat_id, None))

        task.add_done_callback(_forget)

    async def quiesce_harvests(self, session_id: str) -> None:
        """Stop this session's turn-end harvesting and wait for one in flight.

        Called by `DELETE /api/v1/sessions/{id}` BEFORE its own harvest and
        before `kill()`. The harvest gate alone is not enough there: it
        serializes two harvests against each other, but nothing stopped a
        background turn-end harvest from starting (or resuming from its
        deferred re-run) after the delete's harvest returned and then reading
        a sandbox `kill()` was already tearing down — a truncated harvest, and
        rows for files whose bytes never made it (Devin review round 6).

        Idempotent, and never raises: a delete must not fail because a
        harvest did. The flag is cleared by `kill()`, by which point the
        session's pump is gone and nothing can schedule another.
        """
        task = self._close_harvests(session_id)
        if task is not None:
            logger.info("quiesce_harvests: waiting for the in-flight harvest of %s", session_id)
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task

    def _close_harvests(self, session_id: str) -> asyncio.Task | None:
        self._harvest_closed.add(session_id)
        self._harvest_rerun.discard(session_id)
        self._harvest_rerun_turn_ids.pop(session_id, None)
        task = self._harvest_tasks.get(session_id)
        return task if task is not None and not task.done() else None

    async def harvest_session_now(self, session_id: str, *, turn_id: str | None = None) -> HarvestSummary:
        """Serialized entry point for :meth:`_harvest_session_locked` — see
        that method for what a harvest actually does.

        The gate is per session and shared by both call sites (turn end and
        ``DELETE /api/v1/sessions/{id}``), so two harvests for the same
        session never list ``outputs/`` concurrently and the second one
        skips what the first already stored instead of duplicating it. The
        registry entry is refcounted and dropped by its last caller.

        ``turn_id`` names the turn this harvest is for — the turn-end call
        site passes its own, the delete path passes none (a session teardown
        harvests whatever is left, owned by no single turn).
        """
        async with self.harvest_gate(session_id):
            return await self._harvest_session_locked(session_id, turn_id=turn_id)

    @contextlib.asynccontextmanager
    async def harvest_gate(self, session_id: str) -> AsyncIterator[None]:
        """Hold this session's harvest mutex for the duration of the block.

        PUBLIC on purpose: :meth:`harvest_session_now` is not the only
        harvest in the codebase. ``app.chat.headless._harvest_after_turn``
        calls ``harvest_session_artifacts`` directly (it carries its own
        ``agent_api_artifact_*`` caps and its own explicit attribution), and
        a one-shot run's ``done`` frame reaches BOTH it and the manager's
        turn-end hook — so without a gate they could list ``outputs/``
        concurrently and each insert a row for the same object key, the
        exact duplicate `harvest_session_now`'s own gate was added to stop
        (PR #2487 review). One mutex, every harvest of a given session
        behind it, whichever door it came in by.

        The block must not call anything that re-enters this gate for the
        same session; today's two holders (`_harvest_session_locked` and
        the headless harvest) both hold it only around the listing + upload.
        """
        gate = self._harvest_gates.get(session_id)
        if gate is None:
            gate = _HarvestGate()
            self._harvest_gates[session_id] = gate
        gate.waiters += 1
        try:
            async with gate.lock:
                yield
        finally:
            gate.waiters -= 1
            if gate.waiters <= 0 and self._harvest_gates.get(session_id) is gate:
                del self._harvest_gates[session_id]

    async def _harvest_session_locked(self, session_id: str, *, turn_id: str | None = None) -> HarvestSummary:
        """Copy whatever this session wrote to ``outputs/`` out of the
        sandbox and into the object store + ``agent_artifacts`` — the ONE
        harvest both call sites run (#2268, spec 2026-09-15).

        Callers: the turn-end hook (``_harvest_turn_artifacts``) and
        ``DELETE /api/v1/sessions/{id}`` (``app/api/agent_sessions.py``),
        which awaits this BEFORE ``kill()`` tears the sandbox down.

        Serialized per session by ``self._harvest_gates`` (PR #2487 review):
        ``_harvest_tasks``/``_schedule_artifact_harvest`` is the turn-end
        path's own one-at-a-time gate and does not see the DELETE path,
        which calls this method directly — so a delete racing an in-flight
        turn-end harvest for the SAME session used to let both list
        ``outputs/`` before either had written its rows and each insert a
        duplicate ``agent_artifacts`` row for every file. The gate here is
        held by whoever is actually running the body, never by an outer
        caller, so the turn-end path can never await itself; the loser of
        the race simply runs second and skips by ``object_key``.

        Attribution comes from the SESSION row, never from whoever is live or
        whoever is deleting: ``users_repo().get_by_email(session.user_email)``
        for the owner, ``session.agent_id`` (nullable) for the agent. A
        creator email that no longer resolves to a user row skips the harvest
        and logs — it is never re-attributed to another identity.

        Budget is the remaining PER-SESSION one (``chat_session_budget``), so
        calling this again at delete time neither re-reads what an earlier
        turn already stored nor re-opens a cap the session has already spent.

        Never raises: a delivered answer must not become an error, and a
        delete must not fail, because a harvest did. This includes
        ``self._repo.get_session`` itself (the DB call most likely to fail,
        e.g. an unreachable system DB) — it runs INSIDE the try below, same
        as every other step, so ``agent_id`` starts at ``None`` and is only
        ever read back out through the ``_skip`` closure (never captured by
        value ahead of time).
        """
        from app.chat.artifact_harvest import HarvestSummary

        agent_id: str | None = None

        def _skip(reason: str, owner_user_id: str | None = None) -> HarvestSummary:
            return HarvestSummary(
                session_id=session_id,
                agent_id=agent_id,
                owner_user_id=owner_user_id,
                skipped=reason,
            )

        try:
            from app.chat import artifact_harvest
            from app.chat.artifact_harvest import chat_session_budget, harvest_session_artifacts

            if artifact_harvest.object_store() is None:
                # Nowhere to put the bytes (signed-URL distribution not
                # configured). Checked FIRST — before even reading the
                # session row — so an instance without an object store
                # spends no DB read per turn, let alone a user lookup, an
                # engine token mint, or a listing round trip. `agent_id` is
                # still `None` here (the session row was never read), which
                # is why `_skip` reads it lazily rather than by value.
                logger.debug(
                    "artifact harvest: object store not configured — skipping session %s",
                    session_id,
                )
                await self._record_turn_outputs(session_id, turn_id)
                return _skip("no_object_store")

            session = self._repo.get_session(session_id)
            agent_id = getattr(session, "agent_id", None)

            owner_email = getattr(session, "user_email", None)
            if not owner_email:
                logger.debug("artifact harvest: no session row for %s — skipping", session_id)
                return _skip("no_session_row")

            owner_user_id = (users_repo().get_by_email(owner_email) or {}).get("id")
            if not owner_user_id:
                logger.debug(
                    "artifact harvest: no user row for %s — skipping session %s",
                    owner_email,
                    session_id,
                )
                return _skip("no_user_row")

            live = self._live.get(session_id)
            if live is None:
                # Already torn down, paused with no handle, or never spawned a
                # sandbox at all (a session created but never messaged).
                return _skip("not_live", owner_user_id)

            budget = chat_session_budget(session_id)
            if budget is None:
                # The session's VERSION HISTORY ceiling — the only hard stop
                # left (round 9). Being at the live cap is not one: a rewrite
                # of a file the session already has replaces its predecessor
                # rather than growing the live set, so the harvest still runs
                # and refuses new names per file. `chat_session_budget` has
                # already logged either way, and nothing already harvested is
                # touched.
                return _skip("at_cap", owner_user_id)
            max_bytes, max_files = budget

            handle = await self._artifact_files_handle(live)
            if handle is None:
                return _skip("no_files_handle", owner_user_id)

            artifacts = await harvest_session_artifacts(
                session_id,
                agent_id,
                owner_user_id,
                handle,
                max_bytes=max_bytes,
                max_files=max_files,
                turn_id=turn_id,
            )
            return HarvestSummary(
                session_id=session_id,
                agent_id=agent_id,
                owner_user_id=owner_user_id,
                artifacts=artifacts,
            )
        except Exception:
            logger.exception("artifact harvest failed for %s — the caller is unaffected", session_id)
            return _skip("error")

    async def _record_turn_outputs(self, session_id: str, turn_id: str | None) -> None:
        live = self._live.get(session_id)
        if turn_id is None or live is None:
            return
        handle = await self._artifact_files_handle(live)
        if handle is None:
            return
        from app.chat.turn_outputs import record_turn_outputs

        await record_turn_outputs(session_id, turn_id, handle)

    async def _harvest_turn_artifacts(self, live: LiveSession, turn_id: str | None = None) -> None:
        """Turn-end hook: harvest this session's ``outputs/`` (#2268).

        A chat deliverable used to live only inside the sandbox, so once the
        idle reaper paused the session its files were gone — for
        ``provider: kai-agent`` irrecoverably, since the engine rebuilds a
        resumed sandbox from the workspace tarball and a produced file was
        never a tarball member. Harvesting at the end of every turn is what
        makes the Files panel independent of a live sandbox.

        Cheap by construction: one directory listing per turn, and an
        already-harvested file is skipped by ``object_key`` BEFORE its bytes
        are read (``harvest_session_artifacts``), so an unchanged
        ``outputs/`` costs exactly that listing.

        A thin wrapper on purpose: ``harvest_session_now`` is the shared
        implementation the delete path runs too, so a fix here reaches both.
        ``live.turn_id`` is threaded through so every file this batch writes
        is attributed to the turn that made it (see ``harvest_session_now``).
        """
        await self.harvest_session_now(live.chat_id, turn_id=turn_id or live.turn_id)

    async def _artifact_files_handle(self, live: LiveSession):
        """The sandbox file API the harvest reads ``outputs/`` through, or
        ``None`` when this session has none.

        Two shapes behind one seam:

        - native sandbox providers (``docker``) — the live handle's own file
          API (``handle.files``), exactly what the agent-API call sites pass;
        - engine-backed providers (``kai-agent``) — an ``EngineFilesHandle``
          over the engine's sandbox file routes, because the engine handle
          speaks turns, not files. Without it the harvest would silently skip
          the one provider whose sandbox lifetime Agnes does not control.
        """
        from app.chat.kai_engine_files import EngineFilesHandle, is_engine_sandbox

        if not is_engine_sandbox(self._config):
            handle = live.handle
            if handle is None or getattr(handle, "files", None) is None:
                return None
            return handle

        base_url = str(getattr(self._config, "kai_agent_url", "") or "").strip()
        if not base_url:
            return None
        try:
            token = await asyncio.to_thread(_mint_engine_files_token, live.user_email, live.chat_id)
        except Exception:
            # Almost always an unset KAI_HOST_JWT_SECRET (the mint's own
            # 503) — an operator problem the engine provider reports far
            # more loudly than a harvest can.
            logger.warning(
                "artifact harvest: could not mint an engine session token for %s — skipping",
                live.chat_id,
                exc_info=True,
            )
            return None
        from app.chat.artifact_harvest import CHAT_ARTIFACT_MAX_BYTES

        return EngineFilesHandle(
            base_url=base_url,
            chat_id=live.chat_id,
            token=token,
            max_read_bytes=CHAT_ARTIFACT_MAX_BYTES,
        )

    async def _broadcast(self, live: LiveSession, frame: dict, *, only_to: str | None = None) -> None:
        """Send a frame to every sink, snapshotting the list first so a
        concurrent add/remove can't mutate it mid-iteration. Dead sinks are
        removed and closed after the loop. A failing sink never aborts the
        broadcast to the others.

        Stamps ``seq``/``id`` onto ``frame`` (wave-2F task 2 — see
        app.chat.frame_seq) BEFORE fanning out, so this is the single seam
        every runner frame and every manager-originated broadcast (ready /
        error / cancelled / session_renamed) shares — Slack and web
        sinks all see the same stamped envelope. ``frame`` is
        mutated in place: callers that also stash it (e.g.
        ``_pump_subprocess_to_ws`` appending to ``live.turn_buffer`` after
        this returns) see the stamped version too, so a later turn-buffer
        replay carries the original seq/id rather than getting re-stamped.

        The stamp + fan-out loop runs under ``live._broadcast_lock`` (see its
        field docstring) so seq assignment and delivery are serialized per
        session — two concurrent Tasks calling ``_broadcast`` for the same
        ``live`` can never have the later-stamped (higher-seq) frame win the
        race to a sink. The lock is released before the dead-sink cleanup
        below, which is unrelated to ordering and would otherwise hold it
        across the (also-unrelated) ``_on_all_sinks_gone`` bookkeeping.

        The chat-out replay-stream append (``append_frame``) deliberately
        runs OUTSIDE this lock (2026-07-18 latency fix): it used to run
        inside, which put a full coordination-backend round trip (a Redis
        ``XADD``) between every streamed token and its delivery to sinks —
        under the ``redis`` backend that serializes an entire session's
        live token-by-token delivery behind Redis latency, for no
        correctness benefit (append_frame is best-effort and independent
        of delivery — see app.chat.replay's module docstring). Moving it
        out means two concurrent ``_broadcast`` calls for the same session
        can now complete their (unlocked) appends in a different order
        than their (locked) stamps; both ``stream_read`` implementations
        sort by the frame's own ``seq`` field to correct for that on read,
        so this is safe for anything that reads the stream back (see
        ``app.coordination.memory``/``app.coordination.redis_backend``).
        """
        dead: list[SinkEntry] = []
        if frame.get("type") in ("approval_resolved", "question_resolved"):
            self._card_facts.card_resolved(live.chat_id, frame, self._card_answers.winning_surface)
        async with live._broadcast_lock:
            # The turn's id rides the same envelope as its seq (spec 3.2), so
            # a client can group a turn's frames and name the turn it is
            # giving feedback about. `setdefault`: a frame that already
            # carries an id (a replay of a buffered frame from an earlier
            # turn) keeps its own.
            #
            # The EXECUTING turn's id, not the last delivered one: a message
            # delivered mid-turn waits behind the running turn, and labelling
            # the running turn's answer with the waiting turn's id handed it
            # to the wrong request (an agent-session POST ended with the
            # previous turn's answer).
            executing = _executing_turn_id(live)
            if executing and frame.get("type") in _TURN_FRAME_TYPES:
                frame.setdefault("turn_id", executing)
            stamp_frame(live.chat_id, frame)
            for entry in list(live.sinks):
                if getattr(live, "channel_seat", False) and not isinstance(entry.sink, ChannelBufferSink):
                    continue
                if only_to is not None and entry.participant_email != only_to:
                    continue
                try:
                    await entry.sink.send_json(frame)
                except Exception:
                    logger.warning("sink send failed for %s", live.chat_id)
                    dead.append(entry)
        # wave-2F task 3, latency-fix note above: append AFTER the lock is
        # released — never raises (best-effort, see append_frame).
        if only_to is None:
            if not getattr(live, "channel_seat", False):
                await append_frame(live.chat_id, frame)
            self._push.card_resolved(live, frame)
            if frame.get("type") in ("approval_resolved", "question_resolved") and frame.get("request_id"):
                self._card_inbox.card_resolved(live, frame)
                self._card_answers.card_closed(live.chat_id, str(frame["request_id"]))
        for entry in dead:
            if entry in live.sinks:
                live.sinks.remove(entry)
            self._spawn_background(self._safe_close(entry.sink))
        # A dead-sink sweep can be the moment the LAST sink disappears (e.g.
        # a co-drive joiner's socket died without a clean detach_sink). Fire
        # the same on-detach policy detach_sink would have, or the session
        # outlives its audience until the idle reaper notices.
        if dead and not live.sinks and live.state == SessionState.ACTIVE:
            self._on_all_sinks_gone(live)
        if dead:
            # The sweep may have removed the only client that could answer a
            # card raised on an EARLIER frame — the same lapse detach_sink
            # covers, arriving through the other door.
            await self._renotify_unattended_approvals(live)

    async def announce_user_message(
        self,
        chat_id: str,
        *,
        text: str,
        sender_email: str | None,
        message_id: str,
        client_msg_id: str | None,
    ) -> None:
        """Show a persisted user message to every socket attached to the session,
        so a second tab sees the question beside the answer it is about to get.
        The tab that sent it already echoes it and matches this frame by
        ``client_msg_id`` / ``message_id``."""
        live = self._live.get(chat_id)
        if live is None or getattr(live, "channel_seat", False):
            return
        frame: dict = {"type": "user_msg", "content": text, "sender_email": sender_email, "message_id": message_id}
        if client_msg_id:
            frame["client_msg_id"] = client_msg_id
        await self._broadcast(live, frame)

    @staticmethod
    async def _safe_close(sink) -> None:
        try:
            await sink.close()
        except Exception:
            pass

    async def _wait_for_exit_and_respawn(self, live: LiveSession, session_dir: Path) -> None:
        waited: list[Any] = []
        await self._watch_runner_exit(live, session_dir, waited)
        if live.handle is None or (waited and live.handle is waited[-1]):
            self._card_answers.session_closed(live.chat_id)

    async def _watch_runner_exit(self, live: LiveSession, session_dir: Path, waited: list[Any]) -> None:
        """Watch ``live``'s runner subprocess and auto-respawn on crash.

        Critical-2 fix (split-brain on cross-gateway takeover): when another
        gateway's ``_takeover_foreign_session`` destroys THIS gateway's
        sandbox out from under it (see that method's docstring), the
        ``wait()`` below returns a non-zero/crash-like exit here exactly as
        if the runner had genuinely crashed — there is no way to tell the
        two apart from the exit code alone. Blindly respawning in that case
        would mint a brand new sandbox and unconditionally
        ``set_sandbox_ref`` it into the repo row, clobbering the NEW owner's
        already-persisted fresh sandbox_id/runner_pid with this (now
        foreign, doubly-stale) gateway's own — two live runners for one
        chat_id, and the DB pointing at whichever respawn wrote last.
        Before treating a non-zero exit as a real crash, positively confirm
        THIS gateway still holds the routing lease
        (``routing.owner_of(chat_id) == this_gateway_id()``) — deliberately
        the OPPOSITE ambiguity-handling posture from
        ``_renew_routing_leases``'s Critical-3 fix, and intentionally so:
        the two checks protect against different failure modes. A renew
        failure is ambiguous between "genuinely stolen" and "backend
        outage", and wrongly tearing down on an outage is the worse
        mistake (turns a blip into a fleet-wide outage), so that path only
        acts on POSITIVE proof of a different owner. Here, the crash itself
        is not in doubt — ``wait()`` already returned, the sandbox this
        gateway was tracking is gone either way — the only question is
        whether it is now safe to mint a REPLACEMENT. Respawning without
        positive confirmation of continued ownership is the dangerous
        action (a second live runner + a clobbered DB ref if another
        gateway already took over), whereas skipping a respawn when we
        merely couldn't confirm ownership (e.g. a coordination-backend
        blip at exactly this moment) just leaves this one session
        DEAD-until-the-user-reconnects — self-healing, not a leak. So
        anything other than an exact, positive match — a different
        concrete gateway (genuine takeover) OR ``None`` (unclaimed,
        expired, or the backend is unreachable right now) — means do NOT
        respawn: tear down this gateway's own local bookkeeping only
        (``_teardown_lost_ownership``, which deliberately never touches the
        provider or the repo's sandbox_ref again) and stop.
        """
        while True:
            assert live.handle is not None
            waited_handle = live.handle
            waited.append(waited_handle)
            rc = await waited_handle.wait()
            if live.handle is not waited_handle:
                return
            # Return for intentional terminations: clean exit, kill(), or pause.
            if rc == 0 or live.state in (SessionState.DEAD, SessionState.PAUSED):
                return
            # Non-zero/crash-like exit — but this could be OUR sandbox being
            # destroyed by another gateway's takeover rather than a genuine
            # crash (see this method's docstring). Only trust the crash path
            # if THIS gateway still positively owns the routing lease.
            owner = await asyncio.to_thread(routing.owner_of, live.chat_id)
            this_gw = routing.this_gateway_id()
            if owner != this_gw:
                logger.warning(
                    "session %s: subprocess exited (rc=%s) but routing lease is not "
                    "positively held by this gateway (owner_of=%s, this=%s) — either "
                    "another gateway already took ownership or ownership could not be "
                    "confirmed; tearing down locally instead of respawning (respawning "
                    "here would risk split-brain)",
                    live.chat_id,
                    rc,
                    owner,
                    this_gw,
                )
                await self._teardown_lost_ownership(live.chat_id, live)
                return
            if self._shutting_down:
                logger.info(
                    "session %s: runner exited during server shutdown (rc=%s, sandbox=%s); not counted as a crash",
                    live.chat_id,
                    rc,
                    getattr(live.handle, "sandbox_id", None),
                )
                await self._save_crashed_lifetime(live, reason=crash_recovery.RESTART_REASON)
                self._interrupt_bound_turns(live, crash_recovery.RESTART_REASON)
                if live.turn_in_flight:
                    await self._broadcast(live, {"type": "error", "kind": crash_recovery.RESTART_REASON})
                    self._close_turn(live, {"type": "done"}, reason=crash_recovery.RESTART_REASON)
                    live.turn_in_flight = False
                    self._publish_status(live, state="idle")
                return
            runner_outage = rc == RUNNER_UNREACHABLE_RC
            logger.warning(
                "session %s: runner exited mid-session (rc=%s, sandbox=%s, crash %d of 3)",
                live.chat_id,
                rc,
                getattr(live.handle, "sandbox_id", None),
                live.crash_count + 1,
            )
            await self._save_crashed_lifetime(
                live, reason=crash_recovery.RESTART_REASON if runner_outage else crash_recovery.CRASH_REASON
            )
            self._log_runner_crash_detail(live)
            if self._shutting_down:
                return
            job_bound_at_crash = [
                turn
                for turn in _outstanding_turn_ids(live)
                if self._agent_job_turns.get(live.chat_id, turn) is not None
            ]
            self._interrupt_bound_turns(live, crash_recovery.RESTART_REASON if runner_outage else "runner_gone")
            if runner_outage:
                live.restart_count += 1
            else:
                live.crash_count += 1
            holds_repository_lease = await asyncio.to_thread(knowledge_repository_sandbox.ends_on_crash, live.chat_id)
            if self._shutting_down:
                return
            will_respawn = max(live.crash_count, live.restart_count) < 3 and not holds_repository_lease
            await self._broadcast(
                live,
                {
                    "type": "error",
                    "kind": crash_recovery.RESTART_REASON if runner_outage and will_respawn else "subprocess_crashed",
                    "auto_respawn": will_respawn,
                },
            )
            if not will_respawn:
                live.state = SessionState.DEAD
                if holds_repository_lease:
                    await asyncio.to_thread(knowledge_repository_sandbox.release_after_crash, live.chat_id)
                await self._end_turn_lost_with_runner(live, "runner_gone", keep_partial=True)
                if holds_repository_lease:
                    await self._end_headless_waiters(live)
                self._publish_status(live, outcome="error", state="idle")
                return
            session = self._repo.get_session(live.chat_id)
            if session is None:
                # The session row went away under us, so there is no respawn
                # to make — and with it no redelivery, which is what would
                # otherwise have closed a turn still in flight on its way to
                # opening the replacement.
                await self._end_turn_lost_with_runner(live, "runner_gone")
                return
            try:
                # A companion whose binding no longer holds ENDS here: no
                # replacement runner, the session is dead, the reader is
                # told — recovery never retries it as an ordinary chat (B6).
                refreshed_dir = await self._prepare_companion_respawn(session, live, stage="respawn")
            except CompanionRefused as refused:
                await self._broadcast(live, companion_refusal_frame(refused.reason))
                live.state = SessionState.DEAD
                await self._end_turn_lost_with_runner(live, "runner_gone", keep_partial=True)
                self._publish_status(live, outcome="error", state="idle")
                return
            if refreshed_dir is not None:
                session_dir = refreshed_dir
            durably_tracked = live.durable_turns if self._durable.active(live) else set()
            settled_by_recovery = [
                turn for turn in _outstanding_turn_ids(live) if turn in durably_tracked or turn in job_bound_at_crash
            ]
            try:
                session = await self._recover_runner_before_respawn(live)
            except ChatTurnQuiescing:
                live.state = SessionState.DEAD
                await self._end_turn_lost_with_runner(live, "runner_gone", keep_partial=True)
                self._publish_status(live, outcome="error", state="idle")
                return
            if session is None:
                live.state = SessionState.DEAD
                await self._end_turn_lost_with_runner(live, "runner_gone", keep_partial=True)
                self._publish_status(live, outcome="error", state="idle")
                return
            if settled_by_recovery:
                await self._end_turn_lost_with_runner(live, "runner_lost", turn_ids=settled_by_recovery)
                self._publish_status(live, outcome="error", state="idle")
            if await self._refuse_cancelled_respawn(live.chat_id, sandbox_id=session.sandbox_id, live=live):
                return
            if self._shutting_down:
                return
            try:
                tool_fingerprint = _current_tool_fingerprint()
                new_handle = await self._spawn_runner(session, session_dir)
            except Exception:
                # Same gap, other cause: the respawn raised, so nothing
                # downstream will ever reach this turn's run again. Closed
                # before the failure propagates, exactly as the give-up
                # branch above does.
                #
                # `Exception`, deliberately not `BaseException`: this task is
                # cancelled on purpose by `_pause_live`, `kill()` and
                # `_respawn_co_runner`, and a `CancelledError` caught here
                # would file those as sandbox crashes. It is also not this
                # frame's business to close the run for them — the first two
                # close it themselves with the reason they actually know
                # (`session_paused` / `session_ended`), and after the third
                # the same `LiveSession` keeps serving the turn, so its run
                # is closed by the next delivery exactly as any other
                # mid-turn respawn's is.
                live.state = SessionState.DEAD
                if runner_outage:
                    await self._broadcast(live, {"type": "error", "kind": "subprocess_crashed", "auto_respawn": False})
                await self._end_turn_lost_with_runner(live, "runner_gone")
                self._publish_status(live, outcome="error", state="idle")
                raise
            await self._install_runner(live, new_handle, fresh_runner=True)
            live.tool_set_fingerprint = tool_fingerprint
            live.state = SessionState.ACTIVE
            # Refresh the persisted refs or a later pause/resume cycle would
            # try to reconnect the DEAD sandbox and lose the agent context.
            pushed = await self._push_respawned_runner_tickets(live)
            if self._shutting_down:
                return
            if pushed:
                await self._broadcast(live, {"type": "ready"})
            # Conversation continuity for the fresh runner now travels as a
            # restored-context transcript uploaded in _spawn_runner (see
            # _build_restore_context) — full user+assistant history appended
            # to the agent's system prompt, instead of replaying the last 3
            # raw user messages over stdin (which dropped assistant/tool
            # context and ran one full LLM turn per replayed message).
            # Replace (not append) the per-session pump task so the task
            # list does not grow unboundedly across crash respawns.  The old
            # pump returned on EOF; cancel it for hygiene, then drop it from
            # `tasks` before spawning the new one.
            old_pump = live.current_pump
            if old_pump is not None and not old_pump.done():
                old_pump.cancel()
                try:
                    await old_pump
                except (asyncio.CancelledError, Exception):
                    pass
            if old_pump is not None and old_pump in live.tasks:
                live.tasks.remove(old_pump)
            new_pump = asyncio.create_task(self._pump_subprocess_to_ws(live))
            live.current_pump = new_pump
            live.tasks.append(new_pump)
            with contextlib.suppress(ChatTurnQuiescing):
                await self._redeliver_pending_question(live)
            # Loop back to wait on the new handle.

    async def _end_turn_lost_with_runner(
        self, live: LiveSession, reason: str, *, turn_ids: list[str] | None = None, keep_partial: bool = False
    ) -> None:
        lost = turn_ids if turn_ids is not None else _outstanding_turn_ids(live)
        head = lost[0] if lost else None
        self._close_turn(live, {"type": "done"}, turn_id=head, reason=reason)
        if not keep_partial:
            for turn_id in lost:
                if turn_id in live.turns_undone:
                    live.turns_undone.remove(turn_id)
                live.deferred_turn_opens.pop(turn_id, None)
            if live.turn_in_flight:
                self._note_turn_outcome(live, "error")
            live.turn_in_flight = False
            self._record_answer_ended(live, head)
            live.turn_buffer.clear()
            live.live_activity = None
            publish_executing_turn(live.chat_id, live.turns_undone[0] if live.turns_undone else None)
        for turn_id in lost:
            with contextlib.suppress(Exception):
                await asyncio.to_thread(critical_actions.revoke_person_ok, live.chat_id, turn_id)
            if turn_id != head:
                with contextlib.suppress(Exception):
                    await self._broadcast(live, {"type": "error", "kind": "subprocess_crashed", "turn_id": turn_id})
            try:
                await self._broadcast(live, {"type": "done", "completion": COMPLETION_UNVERIFIED, "turn_id": turn_id})
            except Exception:
                logger.warning(
                    "session %s: the terminal frame for a lost runner could not be sent", live.chat_id, exc_info=True
                )

    def _log_runner_exception_type(self, live: LiveSession, exception_type: object) -> None:
        logger.warning(
            "session %s: runner reported an unhandled exception of type %s",
            live.chat_id,
            exception_type
            if isinstance(exception_type, str) and exception_type in _RUNNER_EXCEPTION_TYPES
            else "other",
        )

    def _log_runner_crash_detail(self, live: LiveSession) -> None:
        kind = str(live.turn_error_kind or "")
        logger.warning(
            "session %s: crashed runner's last error kind: %s",
            live.chat_id,
            (kind if kind in _CRASH_LOG_KINDS else "unknown") if kind else "none",
        )

    def _emit_chat_message_event(self, *, chat_id: str, surface: str, sender: str) -> None:
        """Emit one ``chat.message`` usage event per user chat turn.

        Web and Slack turns both funnel through send_user_message, so this is
        the single chokepoint that makes interactive chat visible in
        /admin/telemetry and the adoption DAU — usage_events otherwise only
        sees desktop CC sessions (agnes push) and server product events.
        Best-effort by contract: telemetry must never block or fail a send.

        Takes ``chat_id``/``surface`` directly (not a ``LiveSession``, as
        before wave-2F task 4) so the forward-to-owner path
        (``_forward_inbound_message``) — which has no local ``LiveSession``
        for a session this gateway doesn't own — can emit the same event as
        the direct-owner path without needing one. Implementation lives
        module-level (``emit_chat_message_event``) so the api-role thin
        producer can emit it without a ChatManager (wave-2F final review F1).
        """
        emit_chat_message_event(chat_id=chat_id, surface=surface, sender=sender)

    async def _refresh_native_exec_profile(self, live: LiveSession) -> None:
        """Turn-boundary freshness check for a native runner's execution
        profile (Devin review on #2787, "native session limits remain
        stale"). Mirrors the kai-engine provider's own per-turn
        ``_profile_fingerprint`` re-check in ``_bearer``
        (``app/chat/kai_engine_provider.py``): that path re-mints its
        session JWT the moment the claim it carries goes stale; this is the
        native-runner equivalent for a sandbox process, which cannot be
        handed a new claim mid-life — the only way to make it see a
        tightened profile is to respawn it.

        No-op for an agent-less session, and for a kai-engine-backed one —
        that provider already freshens itself over its own JWT claim, so
        checking here too would just duplicate the read.

        Tolerant of a lookup failure exactly like the kai engine's own
        check: keeps the running sandbox as-is and logs a warning, never
        refuses the turn. An unchanged profile never respawns; the very
        first turn boundary after a spawn or respawn only ADOPTS the
        current fingerprint as a baseline (nothing to compare it against
        yet) rather than respawning a sandbox that has not run a turn.
        """
        if not live.agent_id:
            return
        if self._is_kai_session(live) is True:
            return
        async with live.native_profile_lock:
            try:
                current = await _native_agent_exec_fingerprint(live.agent_id)
            except Exception:
                logger.warning(
                    "native exec profile: refresh failed for agent %s on %s; keeping current limits",
                    live.agent_id,
                    live.chat_id,
                    exc_info=True,
                )
                return
            if live.native_exec_fingerprint is _NATIVE_FP_UNSET:
                live.native_exec_fingerprint = current
                return
            if current == live.native_exec_fingerprint:
                return
            logger.info(
                "native execution profile changed for agent %s on %s; respawning before this turn",
                live.agent_id,
                live.chat_id,
            )
            await self._respawn_native_runner_for_profile_change(live)
            live.native_exec_fingerprint = current

    async def _leave_fast_conversation_for_fixed_model(self, live: LiveSession) -> None:
        from app.chat.copilot_choice import chosen_model
        from app.chat.copilot_policy import FAST_CONVERSATION_PROTOCOL_VERSION, claude_tiers
        from app.chat.copilot_providers import default_model

        if live.expected_runner_protocol != FAST_CONVERSATION_PROTOCOL_VERSION or not live.agent_id:
            return
        agent = await asyncio.to_thread(agents_repo().get_by_id, live.agent_id, include_managed=True)
        row = await asyncio.to_thread(self._repo.get_session, live.chat_id)
        if (
            not (agent and agent.get("model"))
            and await asyncio.to_thread(default_model, live.surface) is None
            and await asyncio.to_thread(claude_tiers, self._config)
            and await asyncio.to_thread(chosen_model, row, self._config) is None
        ):
            return
        async with live.native_profile_lock:
            if live.expected_runner_protocol != FAST_CONVERSATION_PROTOCOL_VERSION:
                return
            logger.info(
                "%s no longer runs on Claude's tiers; replacing its fast executor before this turn", live.chat_id
            )
            await self._respawn_native_runner_for_profile_change(live)

    async def _sync_native_uploads(self, live: LiveSession) -> None:
        if getattr(self._provider, "provides_own_credentials", False) is True or live.session_dir is None:
            return
        try:
            await asyncio.to_thread(
                self._workdir_mgr.sync_session_uploads, live.session_dir, live.user_email, live.chat_id
            )
        except OSError:
            logger.warning(
                "chat uploads: could not refresh uploads for %s before the turn", live.chat_id, exc_info=True
            )

    async def _respawn_native_runner_for_profile_change(self, live: LiveSession) -> None:
        """Kill and replace this session's native sandbox because its
        agent's execution profile changed since it was spawned, so the turn
        about to be delivered runs under the CURRENT
        ``AGNES_MAX_TURNS``/``AGNES_PER_TOOL_CALL_SECONDS`` instead of the
        ones the sandbox booted with — a native runner reads both once, at
        ``ClaudeAgentOptions`` construction, and never again
        (``app/chat/runner.py``).

        Kills the runner, spawns a new one and swaps the tasks,
        for these reasons — cancel the crash-respawn watcher BEFORE the kill
        so it never mistakes this intentional exit for a crash and
        double-respawns; conversation continuity travels via the
        restored-context transcript ``_spawn_runner`` uploads, never a stdin
        replay — but keeps the SAME ``session_dir``/workspace: a profile
        change narrows turn/tool limits, never the grant intersection, so
        there is nothing to recompute there.

        Deliberately does NOT call ``_redeliver_pending_question``: unlike a
        crash respawn, the caller (``_refresh_native_exec_profile``, called
        from ``_deliver_local_user_message`` before its own stdin write) is
        about to deliver the very message this respawn was triggered for —
        there is no orphaned prior turn to resend.
        """
        session = self._repo.get_session(live.chat_id)
        if session is None:
            return
        session_dir = live.session_dir
        if session_dir is None:
            return
        old_wait = live.current_wait
        if old_wait is not None and not old_wait.done():
            old_wait.cancel()
            try:
                await old_wait
            except (asyncio.CancelledError, Exception):
                pass
        if old_wait is not None and old_wait in live.tasks:
            live.tasks.remove(old_wait)
        live.current_wait = None
        if _requires_verified_retirement(session):
            if not await self._retire_fixed_refs(session):
                raise ChatTurnQuiescing(live.chat_id)
            session = await asyncio.to_thread(self._repo.get_session, live.chat_id)
            if session is None:
                raise SessionNotFound(live.chat_id)
        elif live.handle is not None:
            try:
                await live.handle.kill()
            except Exception:
                logger.exception("_respawn_native_runner_for_profile_change: kill old handle failed")
        tool_fingerprint = _current_tool_fingerprint()
        new_handle = await self._spawn_runner(session, session_dir)
        await self._install_runner(live, new_handle, fresh_runner=True)
        live.tool_set_fingerprint = tool_fingerprint
        live.state = SessionState.ACTIVE
        if await self._push_respawned_runner_tickets(live):
            await self._broadcast(live, {"type": "ready"})
        old_pump = live.current_pump
        if old_pump is not None and not old_pump.done():
            old_pump.cancel()
            try:
                await old_pump
            except (asyncio.CancelledError, Exception):
                pass
        if old_pump is not None and old_pump in live.tasks:
            live.tasks.remove(old_pump)
        new_pump = asyncio.create_task(self._pump_subprocess_to_ws(live))
        live.current_pump = new_pump
        live.tasks.append(new_pump)
        new_wait = asyncio.create_task(self._wait_for_exit_and_respawn(live, session_dir))
        live.current_wait = new_wait
        live.tasks.append(new_wait)

    async def _enforce_sender_limits(
        self, sender: str, chat_id: str, live: LiveSession | None, text: str | None = None
    ) -> None:
        """Sender-keyed daily-budget / per-session-token / rate-limit gate
        shared by both send_user_message's direct-owner path and the
        forward-to-owner path (wave-2F task 4, ``_forward_inbound_message``).

        ``live`` is the local sink to broadcast an in-band error frame to
        when the caller has one (the owner path always does); the forward
        path has none (this gateway doesn't host the session), so it passes
        ``None`` — the cap is still fully enforced (the sender still gets a
        raised, catchable exception), just without the extra WS error frame,
        since there is no local socket to put it on.

        Implementation lives module-level (``enforce_sender_limits``) so
        the api-role thin producer — a process with NO ChatManager — runs
        the exact same gate (wave-2F final review F1); this wrapper only
        adds the local-sink error broadcast the producer has no use for.
        """
        on_limit = None
        if live is not None:

            async def _notify(frame: dict) -> None:
                # To the SENDER's own sinks only, never a broadcast: in a
                # co-driven conversation the other participants sent nothing
                # and must not read "you've reached your daily spend cap"
                # (review finding on #2050). Unstamped and not appended to
                # the replay stream on purpose — it is a notice to one
                # person about one refused submit, not a turn frame every
                # client should replay on reconnect. A sender with no local
                # sink (a Slack mention forwarded from another gateway) is
                # explained by that surface's own handler instead.
                for entry in [e for e in list(live.sinks) if e.participant_email == sender]:
                    try:
                        await entry.sink.send_json(frame)
                    except Exception:
                        logger.warning("sender-limit notice: sink send failed for %s", chat_id)

            on_limit = _notify
        await enforce_sender_limits(self._repo, self._config, sender, chat_id, text=text, on_limit=on_limit)

    async def _enforce_concurrency_cap_on_resume(self, sender: str, chat_id: str, live: LiveSession) -> bool:
        """The per-user concurrency cap's OTHER enforcement point (TEAG-214
        Devin finding, "Idle turns bypass concurrency cap").

        ``create_session`` checks the cap once, at insert — the only moment a
        brand-new conversation can start counting. But an EXISTING
        conversation that is currently idle or awaiting_answer is exempt from
        the cap (``session_counts_toward_cap``) precisely because it isn't
        doing anything — and this send is what ends that: it is about to set
        ``turn_in_flight`` and make ``derive_state()`` return ``running``,
        which counts. Without a check HERE, a reader at the cap could always
        free a slot by resuming an old conversation instead of creating a
        new one, defeating the cap entirely.

        A no-op (returns ``False``, nothing to release) for a session that
        already counts (``running`` — a second send while one is in flight
        fails elsewhere first — or ``awaiting_approval``, deliberately left
        counting by TEAG-214's own scope): the transition this guards
        against has already happened, so no new slot is needed.

        **Returns ``True`` when it placed a reservation** the caller MUST
        release via :meth:`_release_resume_reservation` once the resumed
        turn's fate is known (delivered, or refused/failed before it
        started) — whichever happens. Devin review follow-up on #2862
        ("Concurrent resumes exceed conversation cap"): checking the cap and
        then, moments later and after several ``await``s, actually starting
        the turn is a classic check-then-act race — two concurrent resumes
        for the SAME user's two different idle conversations could each
        observe "one slot free" and both proceed, together exceeding the
        cap. ``self._get_cap_lock(sender)`` (a per-user lock, cheap and
        uncontended for the overwhelmingly common one-tab-per-user case)
        serializes the check-and-reserve step across a user's own resumes;
        ``self._resuming_chat_ids`` is the reservation itself, counted
        alongside ``session_counts_toward_cap`` until the real
        ``turn_in_flight`` flag takes over that job (or the resume never
        reaches it, in which case releasing the reservation is what frees
        the slot again).
        """
        if session_counts_toward_cap(chat_id, live):
            return False
        async with self._get_cap_lock(sender):
            active_ids = (
                await asyncio.to_thread(self.cap_counted_session_ids, sender)
                if use_pg()
                else self.cap_counted_session_ids(sender)
            )
            active = len(active_ids)
            cap = concurrency_cap_for(self._config, sender)
            if active >= cap:
                message = f"user {sender} has {active} active sessions; cap = {cap}"
                for entry in [e for e in list(live.sinks) if e.participant_email == sender]:
                    try:
                        await entry.sink.send_json({"type": "error", "kind": "concurrency_cap", "message": message})
                    except Exception:
                        logger.warning("concurrency-cap notice: sink send failed for %s", chat_id)
                raise ConcurrencyCapHit(message, active=active, cap=cap, session_ids=tuple(sorted(active_ids)))
            self._resuming_chat_ids.add(chat_id)
            return True

    async def _text_with_voice_handoff(self, live: LiveSession, text: str) -> str:
        from app.chat.kai_engine_provider import KaiEngineHandle

        if isinstance(live.handle, KaiEngineHandle):
            return text
        from src.voice.lifecycle import engine_handoff_context

        try:
            seed = await asyncio.to_thread(engine_handoff_context, live.chat_id)
        except Exception:
            logger.warning("voice handoff lookup failed for %s", live.chat_id, exc_info=True)
            return text
        return f"{seed}\n\n{text}" if seed else text

    async def _plugin_command_text(self, live: LiveSession, text: str) -> str:
        from app.chat.plugin_commands import split_typed_text
        from app.chat.skills_catalog import DELIVERY_SKILLS, marketplace_delivery

        if (
            not split_typed_text(text)[1].lstrip().startswith("/")
            or marketplace_delivery(self._config) != DELIVERY_SKILLS
            or self._is_kai_session(live) is True
        ):
            return text
        try:
            prompt = await asyncio.to_thread(self._plugin_command_prompt, live.chat_id, text)
        except Exception:
            logger.warning("plugin command expansion failed for %s", live.chat_id, exc_info=True)
            return text
        return prompt or text

    def _plugin_command_prompt(self, chat_id: str, text: str) -> str | None:
        from app.chat.plugin_commands import plugin_command_prompt

        session = self._repo.get_session(chat_id)
        if session is None or is_action_mode_session(session):
            return None
        user = self._workdir_mgr.session_marketplace_user(session)
        if user is None:
            return None
        return plugin_command_prompt(None, user, text)

    async def _require_current_session_plugins(self, live: LiveSession, *, may_replace: bool = False) -> None:
        from app.chat.workdir import MarketplaceIdentityUnavailable, MarketplaceSnapshotStale

        if self._is_kai_session(live) is True:
            return
        session = self._repo.get_session(live.chat_id)
        if session is not None and is_action_mode_session(session):
            return
        handle = live.handle
        own_home = session is None or self._is_computer_session(live, session)
        try:
            if session is None or handle is None:
                raise ValueError("session runtime unavailable")
            await asyncio.to_thread(
                functools.partial(
                    self._workdir_mgr.require_session_marketplace_snapshot,
                    session,
                    getattr(handle, "sandbox_id", None),
                    plugin_free_runner_ok=not own_home,
                )
            )
            if live.handle is not handle:
                raise ValueError("session runtime changed during verification")
        except MarketplaceIdentityUnavailable as exc:
            raise self._plugins_unverifiable(session, exc, live) from exc
        except Exception as exc:
            if (
                may_replace
                and isinstance(exc, MarketplaceSnapshotStale)
                and session is not None
                and not own_home
                and not live.turns_undone
                and await asyncio.to_thread(self._workdir_mgr.session_runs_without_plugins, live.chat_id)
            ):
                logger.info("session plugins: replacing the idle runner of %s with one without plugins", live.chat_id)
                async with live.native_profile_lock:
                    await self._respawn_native_runner_for_profile_change(live)
                await self._require_current_session_plugins(live)
                return
            logger.warning("session plugins: snapshot check refused %s: %s", live.chat_id, exc)
            raise SessionPluginsChanged(live.chat_id) from exc

    async def _deliver_local_user_message(
        self,
        live: LiveSession,
        text: str,
        *,
        message_id: str | None = None,
        turn_id: str | None = None,
        sender_email: str | None = None,
        response_format: dict | None = None,
        continuation_note: str = "",
        pending_admission: dict[str, Any] | None = None,
        approval_resume: dict[str, str] | None = None,
    ) -> None:
        """Write ``text`` as a ``user_msg`` stdin frame to ``live``'s runner
        and update local turn-state.

        ``sender_email`` is who actually typed it — see :meth:`_turn_actor_email` for why the
        run record cannot use the owner as a stand-in.

        The common tail shared by send_user_message's direct-owner path and
        ``_inbound_consumer_loop``'s per-entry delivery step (wave-2F task
        4) — factored out so the two can never drift on the wire format or
        the turn-state bookkeeping (turn_buffer/turn_in_flight/
        last_activity/state) that follows a send, regardless of whether the
        text arrived via a direct call or the chat-in:{chat_id} stream.

        This is also where a turn BEGINS for observability (spec 3.2): the
        turn id is minted here, next to ``turn_in_flight`` — unless the
        caller already minted one for the user row it just persisted
        (``send_user_message``, so the row and this turn agree on the same
        id), in which case it is passed in as ``turn_id`` and reused as-is.
        ``message_id`` is that same persisted user row's id when the caller
        has one — ``send_user_message``'s direct-owner path always does,
        and ``_inbound_consumer_loop``'s forwarded-delivery path does too
        once ``produce_inbound_user_message`` published it on the entry
        (#2365 review); an entry from an older replica carries neither key
        and this stays ``None``, same as before.

        The turn context (id, span, published record) is established BEFORE
        the stdin write, not after (review finding on #2365): a fast runner
        can call the broker inside the gap between the write and this
        method's bookkeeping, and that first completion must find the turn
        record already published and the span already open, not a race
        against them. ``turn_in_flight``/``turn_buffer`` stay set only once
        the drain actually succeeds, same as before — nothing outside this
        method may see a turn "in flight" that was never handed to the
        runner. A write/drain failure ends the turn span this call just
        opened (so it is never left dangling and unexported) and re-raises;
        it does not resurrect the previous turn, whose span this call
        already closed as part of establishing the new one.

        BEFORE any of that: a native-runner session with an agent gets its
        execution profile re-checked here, at the turn boundary, and
        respawned first if it has drifted (``_refresh_native_exec_profile``)
        — deliberately OUTSIDE ``_stdin_lock`` below, since the respawn
        machinery takes that same lock itself (``_push_ticket_frame``) and
        it is not reentrant. By the time the lock below is taken,
        ``live.handle`` already points at whatever runner should receive
        this message.
        """
        timing_origin = time.monotonic_ns() if live.expected_runner_protocol == 4 else None
        timing_points: list[tuple[str, int]] = []

        def mark_delivery(stage: str) -> None:
            if timing_origin is not None and len(timing_points) < 32:
                timing_points.append((stage, time.monotonic_ns()))

        mark_delivery("delivery_enter")
        await self._require_current_session_plugins(live, may_replace=True)
        await self._enforce_companion_turn(live, sender_email)
        await self._leave_fast_conversation_for_fixed_model(live)
        if live.expected_runner_protocol in (4, 5):
            timeout = (
                max(
                    (
                        datetime.fromisoformat(pending_admission["admission_payload"]["start_deadline_at"])
                        - datetime.now(UTC)
                    ).total_seconds(),
                    0.0,
                )
                if pending_admission is not None
                else 30.0
            )
            await asyncio.wait_for(live.fixed_credentials_ready.wait(), timeout=timeout)
        mark_delivery("credentials_ready")
        await self._refresh_native_exec_profile(live)
        await self._sync_native_uploads(live)
        await self._refuse_cancelled_delivery(live, turn_id)
        mark_delivery("freshness_complete")
        recent_messages = await self._recent_messages(live)
        artifact_states = await self._artifact_states(live, recent_messages)
        note_states = await self._memory_note_states(live, recent_messages)
        brain_page = await self._brain_page_note(live, text, recent_messages)
        app_edits = await self._data_app_edits(live)
        routed_runner = await self._wait_for_routing_readiness(
            live,
            (
                max(
                    (
                        datetime.fromisoformat(pending_admission["admission_payload"]["start_deadline_at"])
                        - datetime.now(UTC)
                    ).total_seconds(),
                    0.0,
                )
                if pending_admission is not None
                else _ROUTING_READY_TIMEOUT_SEC
            ),
        )
        if approval_resume is None:
            await self._supersede_parked_approvals(live)
        original_text = text
        standing_session: Any = None
        standing_version: str | None = None
        standing_note = ""
        setup_version: str | None = None
        outcomes_to_tell: dict[str, str] = {}
        computer_notice: str | None = None
        states_to_tell: dict = {}
        notes_to_tell: dict = {}
        posts_consumed_upto: Any = None
        queued_turn_id: str | None = None
        new_turn_id: str | None = None
        opened_own_turn = False
        write_started = False
        try:
            mark_delivery("stdin_lock_wait")
            async with live._stdin_lock:
                mark_delivery("stdin_lock_acquired")
                await self._refuse_foreign_turn_at_delivery(live.chat_id, turn_id)
                if pending_admission is not None:
                    reason = await self._pending_refusal_reason(live.chat_id, pending_admission)
                    if not self._durable.active(live):
                        await self._settle_pending_refusal(
                            live.chat_id, pending_admission, reason or "admission_disabled"
                        )
                        raise TurnAlreadySettled(turn_id)
                    claimed = await self._durable.claim_pending(live, pending_admission, reason)
                    text = claimed.content
                    original_text = text
                    message_id = claimed.message_id
                    sender_email = claimed.sender_email
                mark_delivery("pending_claim_complete")
                if approval_resume is None:
                    text = await self._plugin_command_text(live, text)
                    artifact_states = await self._fresh_artifact_states(live, artifact_states)
                    text, states_to_tell = self._with_artifact_state_note(live, text, artifact_states)
                    if app_edits:
                        text = data_app_edit_notes.note_for(app_edits) + text
                    text, notes_to_tell = self._with_memory_state_note(live, text, note_states)
                    text, posts_consumed_upto = await self._with_agent_posts_note(live, text)
                    if brain_page and not live.brain_page_told:
                        text = brain_page + text
                        live.brain_page_told = True
                else:
                    app_edits = []
                # Turn bookkeeping runs INSIDE the lock, immediately before
                # the write it describes. `LiveSession` holds exactly one
                # turn — one id, one span, one `agent_runs` row — so
                # whichever delivery installs its turn last is the one the
                # session is "in". Outside the lock that order was decided
                # independently of the order the messages actually reached
                # the runner, so two co-drivers sending at once could have
                # one participant's turn installed while the other's text
                # went first: the answer then closed the wrong run, with the
                # wrong prompt, and the other turn's run was closed as
                # though it had produced nothing. Serializing the pair makes
                # "which turn is open" and "whose message the runner has"
                # the same answer.
                #
                # It does NOT weaken the #2365 ordering it was moved from:
                # the context is still established before the runner can see
                # the message — now with nothing able to interleave in
                # between — which is what that review asked for.
                #
                # A previous turn still open here (a co-driver's message
                # landing mid-turn) would otherwise have its span orphaned —
                # an unended span is never exported at all. Closing it first
                # is a no-op in the ordinary case, where the answer already
                # closed it.
                new_turn_id = turn_id or str(uuid4())
                if live.turns_undone:
                    live.turn_id = new_turn_id
                    live.deferred_turn_opens[new_turn_id] = (message_id, text, sender_email)
                else:
                    opened_own_turn = True
                    self._close_turn(live, {"type": "done"})
                    live.turn_id = new_turn_id
                    live.turn_tool_calls = 0
                    live.turn_tool_spans = {}
                    live.turn_error_kind = None
                    live.turn_error_message = None
                    live.turn_unattended_denials = 0
                    live.turn_unattended_denied_tool = None
                    live.last_turn_outcome = None
                    self._open_turn(live, message_id=message_id, prompt=text, sender_email=sender_email)
                # The turn id rides the frame so a turn-targeted cancel can
                # name a turn the runner has queued rather than started.
                wire_text = text if approval_resume is not None else await self._text_with_voice_handoff(live, text)
                if continuation_note:
                    wire_text = f"{continuation_note}\n{wire_text}"
                if approval_resume is None:
                    standing_session, standing_version, standing_note = await self._standing_instructions_turn(
                        live,
                        turn_id=new_turn_id,
                        message_id=message_id,
                        sender_email=self._turn_actor_email(live, sender_email),
                    )
                    if standing_note:
                        wire_text = f"{standing_note}\n{wire_text}"
                    setup_version, setup_note = await self._own_settings_turn(live)
                    if setup_note:
                        wire_text = f"{setup_note}\n{wire_text}"
                    outcomes_to_tell, outcomes_note = await self._settings_card_outcomes_turn(live)
                    if outcomes_note:
                        wire_text = f"{outcomes_note}\n{wire_text}"
                    computer_notice = self._computer_notices.get(live.chat_id)
                    if computer_notice:
                        wire_text = f"{computer_notice}\n{wire_text}"
                    opening_note = await self._agent_setup_turn(live)
                    if opening_note:
                        wire_text = f"{opening_note}\n{wire_text}"
                mark_delivery("notes_complete")
                frame: dict[str, Any] = {
                    "type": "user_msg",
                    "text": wire_text,
                    "turn_id": live.turn_id,
                }
                if approval_resume is not None:
                    frame["approval_resume"] = approval_resume
                if self._is_kai_session(live) is not True:
                    if getattr(self._config, "harness", "claude-code") == "copilot":
                        frame.update(await self._copilot_live_policy(live))
                    else:
                        frame["model"] = await asyncio.to_thread(runner_model, live.agent_id)
                mark_delivery("policy_complete")
                if frame.get("copilot_routing") is not None or frame.get("copilot_fast_conversation") is True:
                    live.copilot_routed_turns.add(new_turn_id)
                if response_format is not None:
                    frame["response_format"] = response_format
                elif sender_email and self._follow_up_mergeable(live, live.turn_id):
                    frame["mergeable"] = True
                    frame[runner.MERGE_GROUP] = sender_email.casefold()
                payload = json.dumps(frame) + "\n"
                # Queued BEFORE the write, still under the lock (so the queue
                # order is the stdin order): `drain()` can yield under write
                # back-pressure, and a runner that already started this turn
                # must find it here — its `done` would otherwise pop nothing
                # and leave this turn as a stale head, and its delegation
                # would be followed by this call resetting the budget.
                # Track C7: a turn gets its own one-delegation budget when it
                # starts EXECUTING. Delivered behind a running turn, it is
                # only queued — the running turn keeps the budget it already
                # spent, and the ``done`` that lets this one run resets it
                # (``_pump_frames``).
                queued_turn_id = live.turn_id
                if not live.turns_undone:
                    live.delegated_this_turn = False
                live.turns_undone.append(queued_turn_id)
                publish_executing_turn(live.chat_id, live.turns_undone[0])
                if pending_admission is None:
                    await self._durable.reserve(live, queued_turn_id, sender_email)
                await self._require_current_session_plugins(live)
                if routed_runner is not None and (
                    live.handle is not routed_runner[0] or live.runner_generation != routed_runner[1]
                ):
                    raise TimeoutError
                mark_delivery("dispatch_authority_complete")
                stdin = live.handle.stdin
                write_started = True
                mark_delivery("stdin_write")
                stdin.write(payload.encode("utf-8"))
                await live.handle.stdin.drain()
                mark_delivery("stdin_drained")
                if timing_origin is not None:
                    with contextlib.suppress(Exception):
                        logger.info(
                            "chat_timing_v1 %s",
                            json.dumps(
                                {
                                    "kind": "copilot_delivery",
                                    "chat_id": live.chat_id,
                                    "turn_id": queued_turn_id,
                                    "origin_ns": timing_origin,
                                    "points_ms": [
                                        (stage, round((at - timing_origin) / 1_000_000, 3))
                                        for stage, at in timing_points
                                    ],
                                },
                                separators=(",", ":"),
                            ),
                        )
                if standing_version is not None:
                    live.standing_instructions_version = standing_version
                if setup_version is not None:
                    live.own_settings_version = setup_version
                live.settings_card_outcomes_told.update(outcomes_to_tell)
                live.artifact_states_told.update(states_to_tell)
                if app_edits:
                    await asyncio.to_thread(data_app_edit_notes.mark_told, live.chat_id, app_edits)
                live.memory_notes_told.update(notes_to_tell)
                if computer_notice:
                    self._computer_notices.pop(live.chat_id, None)
                await self._durable.mark_delivered(live, queued_turn_id)
                if posts_consumed_upto is not None:
                    await self._consume_agent_posts(live.chat_id, posts_consumed_upto)
                dispatched_run = live.run_for_turn.get(queued_turn_id)
                if dispatched_run is not None:
                    self._run_dispatch[(live.chat_id, queued_turn_id)] = (
                        dispatched_run,
                        getattr(live.handle, "sandbox_id", None) or None,
                    )
                # A pending tool-call-budget stall is what this message most
                # likely resumes (the "continue" the Slack/web nudge asked
                # for) — cleared unconditionally rather than only when the
                # text says "continue": ANY next message reaches the same
                # waiting runner and un-parks the turn, so an unrelated new
                # message clears it too, same as the runner's own state.
                #
                # Cleared HERE, still inside `_stdin_lock`, rather than after
                # the lock is released (review on #2460, round 3): the
                # forwarded-delivery-failure path in `_inbound_consumer_loop`
                # takes the same lock around its own read of this exact
                # field, so that read can never observe a half-updated
                # state. It does NOT fully close the race against that
                # path's Slack notification — round 4 moved the actual
                # `send_json` back OUTSIDE the lock (holding a runner's
                # stdin lock across an external HTTP call blocked every
                # other write to this session for the length of a Slack
                # round trip, a worse regression than the rare stale nudge
                # it prevented) — so a message can still resolve the stall
                # in the narrow gap between that read and the Slack request
                # actually landing. Accepted: worst case is one redundant
                # "continue" reminder, never a missed one.
                live.pending_confirmation = None
        except asyncio.CancelledError:
            if (
                pending_admission is not None
                and turn_id is not None
                and turn_id in live.durable_turns
                and not write_started
            ):
                try:
                    await self._durable.settle_unwritten_admission(live, turn_id)
                except Exception:
                    logger.warning("chat %s: settling a cancelled admission failed", live.chat_id, exc_info=True)
            if queued_turn_id is not None and not write_started and queued_turn_id in live.turns_undone:
                live.turns_undone.remove(queued_turn_id)
                publish_executing_turn(live.chat_id, live.turns_undone[0] if live.turns_undone else None)
                live.deferred_turn_opens.pop(queued_turn_id, None)
                try:
                    await self._durable.settle_failed_delivery(live, queued_turn_id, write_started)
                except Exception:
                    logger.warning("chat %s: settling a cancelled delivery failed", live.chat_id, exc_info=True)
            raise
        except agent_job_turns.JobSessionBusy:
            raise
        except BaseException as exc:
            if not isinstance(exc, Exception) and pending_admission is None:
                raise
            if (
                pending_admission is not None
                and turn_id is not None
                and turn_id in live.durable_turns
                and not write_started
            ):
                await self._durable.settle_unwritten_admission(live, turn_id)
            # The message never reached the runner. `turn_in_flight` and
            # `turn_buffer` were never touched (they are only set below,
            # after a successful drain), so the only thing this call leaves
            # behind is the span/record just opened above -- close it the
            # same way an ordinary answer-less turn end does (a "done" with
            # no assistant frame) so it is never left dangling and
            # unexported, then let the caller see the original failure.
            # The runner never got it, so it owes no `done` for it either.
            if queued_turn_id is not None and queued_turn_id in live.turns_undone:
                live.turns_undone.remove(queued_turn_id)
                publish_executing_turn(live.chat_id, live.turns_undone[0] if live.turns_undone else None)
            if queued_turn_id is not None:
                await self._durable.settle_failed_delivery(live, queued_turn_id, write_started)
            if standing_session is not None:
                await asyncio.to_thread(standing_capture.end_context, live.chat_id, new_turn_id)
            was_still_deferred = new_turn_id is not None and new_turn_id in live.deferred_turn_opens
            if new_turn_id is not None:
                live.deferred_turn_opens.pop(new_turn_id, None)
            revealed_while_waiting = (
                not opened_own_turn
                and not was_still_deferred
                and new_turn_id is not None
                and live.turn_id == new_turn_id
            )
            if opened_own_turn or revealed_while_waiting:
                live.turn_error_kind = "delivery_failed"
                self._close_turn(live, {"type": "done"}, turn_id=new_turn_id)
            raise
        if standing_session is not None:
            await self._apply_standing_command(
                live,
                standing_session,
                new_turn_id,
                message_id,
                original_text,
                self._turn_actor_email(live, sender_email),
            )
        if queued_turn_id is None or queued_turn_id in live.turns_undone:
            if not live.turn_in_flight:
                live.turn_buffer.clear()
                live.live_activity = None
                live.unpaired_approvals.clear()
                live.unpaired_timeout_actions.clear()
                live.turn_interrupted_notice_persisted = False
            live.turn_in_flight = True
            live.turn_started_mono = time.monotonic()
        live.last_activity = datetime.now(UTC)
        if live.state not in (SessionState.DEAD, SessionState.PAUSED):
            live.state = SessionState.ACTIVE
        # The single funnel every delivery path shares (direct send, the
        # role-split inbound consumer, the post-respawn redelivery) — so one
        # call here is what tells a rail row anywhere that this conversation
        # started working, no matter which surface sent the message.
        self._publish_status(live)
        # Auto-title: the FIRST user message is the trigger (TCRD-290). Every
        # path that delivers one funnels through here with the row already
        # persisted — send_user_message and produce_inbound_user_message both
        # append before delivering, the post-restart replay re-sends a row
        # that already exists — so the title lands while the answer is still
        # streaming, and a session whose turn is then refused, capped or lost
        # to a restart is titled all the same. Never lets a scheduling error
        # fail the send: the title is cosmetic, the message is not.
        if not live.auto_title_started:
            try:
                self._maybe_start_auto_title(live)
            except Exception:
                # Leave the session re-armed: a flag stuck at True here would
                # silence the assistant_message backstop for its whole live span.
                live.auto_title_started = False
                logger.exception("auto-title scheduling failed for %s (non-fatal)", live.chat_id)

    def _card_is_open(self, live: LiveSession, request_id: str, *, kind: str) -> bool:
        """Whether ``request_id`` is a card this session is still holding.

        ONE rule for both runtimes (Devin review round 3), from whichever
        source actually knows:

        * the embedded engine handle answers for itself (``knows_approval`` /
          ``knows_question``) — it holds the parked tool call in-process and
          drops an id it no longer has;
        * the native runner's gate lives in another process, so the manager
          uses its OWN registry of cards it published and has not yet seen
          resolved (``live.pending_approvals`` / ``pending_questions``). That
          registry is written BEFORE the fan-out (see ``_consume_frames``),
          so every card a client can possibly have seen is in it, and the
          runner's gate registered its future before emitting the frame, so
          the gate knows the id at least as early as this registry does.

        A probe that raises degrades to True: "cannot tell" is not "unknown",
        and refusing a real answer is worse than writing one the destination
        may drop.
        """
        attr = "knows_approval" if kind == "approval" else "knows_question"
        knows = getattr(live.handle, attr, None)
        if knows is not None:
            try:
                return bool(knows(request_id))
            except Exception:
                logger.warning(
                    "%s raised for %s; treating the card as open and falling through to the write",
                    attr,
                    live.chat_id,
                    exc_info=True,
                )
                return True
        registry = live.pending_approvals if kind == "approval" else live.pending_questions
        return request_id in registry

    async def deliver_approval_decision(
        self,
        chat_id: str,
        request_id: str,
        decision: str,
        *,
        sender_email: str | None = None,
        action_run: bool = False,
        by_person: bool = False,
        by_agent: bool = False,
        change: str = "",
        idempotency_key: str | None = None,
        answered_from: str = UNKNOWN_SURFACE,
    ) -> Delivery:
        """Route a user's approval decision to ``chat_id``'s runner.

        Owner path: one ``approval_decision`` stdin frame (no turn-state
        bookkeeping — the turn is already in flight, suspended inside the
        runner's ApprovalGate). Non-owner path: ride the inbound control
        stream (``command="approval"``) so the owning gateway's consumer
        delivers it — same mechanism as remote kill/cancel. Unknown or
        invalid decisions harden to "deny". Audited either way.

        Returns a :class:`Delivery` describing what the manager OBSERVED —
        ``accepted_local`` (written and drained), ``published`` (handed to
        another gateway), ``no_destination`` (no live runner and nobody else
        owns the session), or ``failed`` (a destination existed but the write/
        publish was not confirmed within the bound, or — for a duck-typed
        ``knows_approval`` handle — the id was already gone). This is
        acceptance, never proof of application: the manager cannot see
        whether the runner is still parked on that request (spec Decision 4).
        ``failed`` in particular does NOT mean the decision never reached the
        sandbox — see :data:`_STDIN_DELIVERY_TIMEOUT_S`'s docstring — so a
        caller must treat the card as unresolved-until-a-resolution-event
        rather than retry the same decision.
        """
        if by_agent:
            return await self._route_approval_decision(
                chat_id, request_id, decision, sender_email=sender_email, action_run=action_run, by_agent=True
            )
        change = _bounded_change(decision if decision in APPROVAL_DECISIONS else "deny", change)
        fingerprint = _approval_fingerprint(decision, change) if idempotency_key else ""

        def route() -> Awaitable[Delivery]:
            return self._route_approval_decision(
                chat_id,
                request_id,
                decision,
                sender_email=sender_email,
                action_run=action_run,
                by_person=by_person,
                change=change,
                idempotency_key=idempotency_key,
                fingerprint=fingerprint,
                answered_from=answered_from,
            )

        card = (chat_id, "approval", request_id)
        replayed = await self._card_answers.replay(
            card, sender=sender_email or "", key=idempotency_key, fingerprint=fingerprint
        )
        if replayed is not None:
            return self._answered_delivery(chat_id, request_id, "approval", replayed)
        if not self._runs_here(chat_id):
            return await route()
        answered = await self._card_answers.answer(
            card,
            sender=sender_email or "",
            key=idempotency_key,
            fingerprint=fingerprint,
            deliver=route,
            surface=answered_from,
        )
        return self._answered_delivery(chat_id, request_id, "approval", answered)

    def _retire_open_cards(self, live: LiveSession) -> None:
        cards = [
            ("approval_resolved", rid) for rid, card in live.pending_approvals.items() if not card.get("parked")
        ] + [("question_resolved", rid) for rid in live.pending_questions]
        for frame_type, request_id in cards:
            self._push.card_resolved(live, {"type": frame_type, "request_id": request_id})
            self._card_inbox.card_retired(live, frame_type, str(request_id))
            self._card_facts.card_resolved(
                live.chat_id,
                {"type": frame_type, "request_id": request_id, "decision": CARD_ENDED},
                self._card_answers.winning_surface,
            )
            self._card_answers.card_closed(live.chat_id, str(request_id))

    def _runs_here(self, chat_id: str) -> bool:
        live = self._live.get(chat_id)
        return live is not None and live.handle is not None

    def _answered_delivery(self, chat_id: str, request_id: str, kind: str, answered: Answered) -> Delivery:
        if answered.verdict == ANSWER_CONFLICT:
            return Delivery(DeliveryOutcome.FAILED, "idempotency_key_reused")
        if answered.verdict == ANSWER_BUSY:
            return Delivery(DeliveryOutcome.FAILED, "answers_busy")
        if answered.verdict != ANSWER_TAKEN:
            return answered.result
        live = self._live.get(chat_id)
        if live is None or live.handle is None or not self._card_is_open(live, request_id, kind=kind):
            return Delivery(DeliveryOutcome.FAILED, "unknown_request")
        return Delivery(DeliveryOutcome.FAILED, "already_answered")

    async def _answer_forwarded(self, chat_id: str, kind: str, entry: dict, fingerprint: str, deliver: Any) -> None:
        key = entry.get("idempotency_key")
        forwarded = entry.get("fingerprint")
        await self._card_answers.answer(
            (chat_id, kind, str(entry.get("request_id", ""))),
            sender=str(entry.get("sender") or ""),
            key=key if isinstance(key, str) and key else None,
            fingerprint=forwarded if isinstance(forwarded, str) and forwarded else fingerprint,
            deliver=deliver,
            surface=client_surface(entry.get("answered_from")),
        )

    async def _route_approval_decision(
        self,
        chat_id: str,
        request_id: str,
        decision: str,
        *,
        sender_email: str | None = None,
        action_run: bool = False,
        by_person: bool = False,
        by_agent: bool = False,
        change: str = "",
        idempotency_key: str | None = None,
        fingerprint: str = "",
        answered_from: str = UNKNOWN_SURFACE,
    ) -> Delivery:
        if decision not in APPROVAL_DECISIONS:
            decision = "deny"
        if by_agent:
            write_audit(
                user_email=sender_email or "",
                action="chat.approval_decision",
                details={"session_id": chat_id, "request_id": request_id, "decision": decision},
                result=critical_actions.PERSON_REQUIRED,
            )
            return Delivery(DeliveryOutcome.FAILED, critical_actions.PERSON_REQUIRED)
        change = change.strip()[: runner.PLAN_CHANGE_MAX_CHARS] if decision == "deny" else ""
        if not action_run and await self._is_action_chat(chat_id):
            return Delivery(DeliveryOutcome.FAILED, "action_mode_approval_via_run")
        if action_run and decision == "allow_session":
            decision = "allow"
        if decision == "allow_session" and self._is_artifact_conversation(chat_id):
            # No standing approval inside a conversation about an artifact
            # (#2983, PM decision 4): "Allow for session" is honoured as a
            # one-off "allow" — BEFORE the audit and before any publish, so
            # the record, the owning gateway and either provider all see
            # the decision that actually applies. Every caller (the
            # WebSocket, the agent API, a forwarded decision) comes through
            # here; `_deliver_local_approval` repeats it for the consumer.
            decision = "allow"
        write_audit(
            user_email=sender_email or "",
            action="chat.approval_decision",
            details={"session_id": chat_id, "request_id": request_id, "decision": decision, "change": bool(change)},
        )
        live = self._live.get(chat_id)
        if live is not None and live.handle is not None:
            # Ask the handle first, when it can answer: the engine provider
            # drops an id it no longer holds (a duplicate, or a card this turn
            # never raised) without posting anything upstream, so writing to
            # stdin and reporting `accepted_local` would be a lie the route
            # then repeats to its caller (spec Decision 5). The native runner
            # handle has no such method, and there a duplicate is a harmless
            # no-op at the gate — its `delivered: true` is honest.
            if not self._card_is_open(live, request_id, kind="approval"):
                return Delivery(DeliveryOutcome.FAILED, "unknown_request")
            if decision != "deny" and not await self._companion_continuation_allowed(live, sender_email):
                # B5c: an AFFIRMATIVE continuation of a companion turn is
                # gated like the turn itself; a deny always lands.
                return Delivery(DeliveryOutcome.FAILED, "companion_access_revoked")
            if (live.pending_approvals.get(request_id) or {}).get("parked"):
                return await self._resume_parked_approval(
                    live, request_id, decision, by_person=by_person, change=change, sender_email=sender_email
                )
            ok = await self._deliver_person_decision(
                live, request_id, decision, by_person=by_person, change=change, sender_email=sender_email
            )
            return Delivery(DeliveryOutcome.ACCEPTED_LOCAL if ok else DeliveryOutcome.FAILED)
        # No local runner. Forward over the inbound control stream ONLY if
        # another gateway positively owns the session (mirror the kill/cancel
        # + send_user_message owner check). Otherwise the session is dead or
        # finished and its pending approval died with it — drop with a log
        # rather than writing a junk queue entry that, if coordination is
        # down, would raise out and knock the caller's WS offline (review
        # finding on #1145).
        try:
            owner = await asyncio.to_thread(routing.owner_of, chat_id)
        except Exception:
            owner = None
        if owner is not None and owner != routing.this_gateway_id():
            try:
                mark_sending(chat_id, request_id)
                await inbound.publish_control(
                    chat_id,
                    "approval",
                    extra={
                        "request_id": request_id,
                        "decision": decision,
                        "sender": sender_email or "",
                        "by_person": by_person,
                        "change": change,
                        "idempotency_key": idempotency_key,
                        "fingerprint": fingerprint,
                        "answered_from": answered_from,
                    },
                )
            except inbound.InboundPublishFailed:
                # Same posture as the cross-gateway kill path below: a
                # coordination hiccup must not escape into the caller's
                # WebSocket reader loop and drop their chat. The decision is
                # lost, but the runner's ApprovalGate has its own timeout
                # and resolves to deny, so the turn still finishes
                # (review finding on #1145).
                logger.warning(
                    "cross-gateway approval decision for %s could not be published (owner %s); "
                    "the pending request will fall through to the gate's own timeout",
                    chat_id,
                    owner,
                )
                return Delivery(DeliveryOutcome.FAILED)
            return Delivery(DeliveryOutcome.PUBLISHED)
        logger.info(
            "approval decision for %s dropped — no live runner and no other gateway owns it",
            chat_id,
        )
        return Delivery(DeliveryOutcome.NO_DESTINATION)

    def _own_runner_install(self, work: Any) -> asyncio.Task:
        task = asyncio.create_task(work)
        self._runner_installs.add(task)
        task.add_done_callback(self._runner_installs.discard)
        task.add_done_callback(lambda done: not done.cancelled() and done.exception())
        return task

    async def _settle_runner_install(self, task: asyncio.Task) -> Any:
        from app.chat.critical_threads import settle_owned

        return await settle_owned(task)

    async def _cleanup_unseated_runner(
        self,
        live: LiveSession,
        handle: SandboxHandle,
        ownership: tuple[Any, str | None, int | None],
        *,
        ref_written: bool = True,
    ) -> None:
        claim, owner, generation = ownership
        current = self._live.get(live.chat_id)
        adopted = current is not None and current.handle is handle
        candidate_identity = self._handle_runtime_identity(handle)
        if current is not None and current.handle is not None and candidate_identity:
            adopted = adopted or self._handle_runtime_identity(current.handle) == candidate_identity
        gateway = isinstance(handle.sandbox_id, str) and handle.sandbox_id.startswith("copilot-gateway:")
        try:
            if not adopted and (claim is not None or generation is None):
                try:
                    await asyncio.wait_for(getattr(handle, "dispose_unseated", handle.kill)(grace_sec=1.0), timeout=10)
                    if (
                        getattr(self._provider_for_reference(handle.sandbox_id), "sandbox_outlives_handle", False)
                        is True
                    ):
                        await asyncio.wait_for(
                            self._provider_for_reference(handle.sandbox_id).destroy(sandbox_id=handle.sandbox_id),
                            timeout=10,
                        )
                except Exception:
                    logger.warning("Unseated runner cleanup failed for %s", live.chat_id, exc_info=True)
                terminated = not gateway or await self._verify_sandbox_terminated(handle.sandbox_id) is True
                if ref_written and terminated:
                    try:
                        cleared = await asyncio.to_thread(
                            self._repo.compare_and_set_runner_ref,
                            live.chat_id,
                            sandbox_id=None,
                            runner_pid=None,
                            expected_sandbox_id=handle.sandbox_id,
                            expected_runner_pid=handle.pid,
                            owner_gateway=owner,
                            owner_generation=generation,
                            **({"expected_protocol_version": 5} if gateway else {}),
                        )
                        if gateway and cleared:
                            self._gateway_runtime_provider().forget_terminated(handle.sandbox_id)
                    except Exception:
                        logger.warning("Unseated runner ref cleanup failed for %s", live.chat_id, exc_info=True)
            elif not adopted:
                detach = getattr(handle, "_detach", None)
                if detach is not None:
                    with contextlib.suppress(Exception):
                        await asyncio.wait_for(detach(), timeout=5)
        finally:
            if claim is not None:
                with contextlib.suppress(Exception):
                    await asyncio.to_thread(claim.release)

    async def _persist_fresh_runner_ref(
        self, live: LiveSession, handle: SandboxHandle
    ) -> tuple[Any, str | None, int | None]:
        generation = live.owner_generation
        owner = routing.this_gateway_id() if generation is not None else None
        claim = None
        applied = False
        try:
            if generation is not None:
                assert owner is not None
                claim = await asyncio.to_thread(
                    self._repo.hold_runner_owner, live.chat_id, owner_gateway=owner, owner_generation=generation
                )
                if claim is None:
                    raise ChatOwnedElsewhere(live.chat_id)
            current = self._live.get(live.chat_id)
            if current is not None and current is not live:
                raise ChatOwnedElsewhere(live.chat_id)
            row = await asyncio.to_thread(self._repo.get_session, live.chat_id)
            contract = getattr(self, "_copilot_contracts", {}).get(live.chat_id)
            if contract == (handle.sandbox_id, handle.pid, 5):
                if (
                    row is None
                    or (row.sandbox_id, row.runner_pid, row.relay_protocol_version)
                    != (handle.sandbox_id, handle.pid, 5)
                    or claim is None
                    or not claim.lock_ref(live.chat_id, (handle.sandbox_id, handle.pid, 5))
                ):
                    raise ChatOwnedElsewhere(live.chat_id)
                applied = True
                return claim, owner, generation
            if row is not None and row.relay_protocol_version in (0, 4, 5):
                raise SessionRuntimeUnavailable(
                    "The existing fixed executor must be confirmed retired before replacement"
                )
            applied = await asyncio.to_thread(
                self._repo.compare_and_set_runner_ref,
                live.chat_id,
                sandbox_id=handle.sandbox_id,
                runner_pid=handle.pid,
                expected_sandbox_id=getattr(row, "sandbox_id", None),
                expected_runner_pid=getattr(row, "runner_pid", None),
                expected_protocol_version=getattr(row, "relay_protocol_version", None),
                owner_gateway=owner,
                owner_generation=generation,
                **(
                    {"new_protocol_version": 0}
                    if (getattr(self, "_copilot_contracts", {}).get(live.chat_id) == (handle.sandbox_id, handle.pid, 4))
                    else {}
                ),
            )
            if not applied:
                raise ChatOwnedElsewhere(live.chat_id)
            return claim, owner, generation
        except BaseException:
            await self._cleanup_unseated_runner(live, handle, (claim, owner, generation), ref_written=applied)
            raise

    async def _abandon_runner_install(self, live: LiveSession, handle: SandboxHandle, persisting: asyncio.Task) -> None:
        try:
            ownership = await asyncio.shield(persisting)
        except asyncio.CancelledError:
            return
        except Exception:
            logger.warning("Cancelled runner installation failed before handoff for %s", live.chat_id, exc_info=True)
            return
        await self._cleanup_unseated_runner(live, handle, ownership)

    async def _abandon_waiting_runner_install(
        self, live: LiveSession, handle: SandboxHandle, owner: str | None, generation: int | None
    ) -> None:
        async with live.runner_protocol_lock:
            claim = None
            try:
                if generation is not None:
                    assert owner is not None
                    claim = await asyncio.to_thread(
                        self._repo.hold_runner_owner, live.chat_id, owner_gateway=owner, owner_generation=generation
                    )
            finally:
                await self._cleanup_unseated_runner(live, handle, (claim, owner, generation), ref_written=False)

    @contextlib.asynccontextmanager
    async def _runner_install_lock(
        self, live: LiveSession, handle: SandboxHandle | None, *, fresh_runner: bool
    ) -> AsyncIterator[None]:
        generation = live.owner_generation
        owner = routing.this_gateway_id() if generation is not None else None
        try:
            await live.runner_protocol_lock.acquire()
        except asyncio.CancelledError:
            if handle is not None and fresh_runner:
                cleanup = self._own_runner_install(
                    self._abandon_waiting_runner_install(live, handle, owner, generation)
                )
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await self._settle_runner_install(cleanup)
            raise
        try:
            yield
        finally:
            live.runner_protocol_lock.release()

    def _routing_gate_applies(self, live: LiveSession) -> bool:
        from app.chat.copilot_policy import selected_copilot

        if not selected_copilot(self._config) or self._is_kai_session(live) is True:
            return False
        if live.expected_runner_protocol not in (None, COPILOT_ROUTING_PROTOCOL_VERSION):
            return False
        return live.confirmed_runtime is None or live.confirmed_runtime[3] == COPILOT_ROUTING_PROTOCOL_VERSION

    async def _awaits_routing_readiness(self, live: LiveSession) -> bool:
        from app.chat.copilot_routing import routed_readiness_required

        if live.routing_ready.is_set() or not live.copilot_preparation_allowed or not self._routing_gate_applies(live):
            return False
        session = await asyncio.to_thread(self._repo.get_session, live.chat_id)
        agent = (
            await asyncio.to_thread(agents_repo().get_by_id, live.agent_id, include_managed=True)
            if live.agent_id
            else None
        )
        return await asyncio.to_thread(routed_readiness_required, session, agent, self._config)

    async def _wait_for_routing_readiness(self, live: LiveSession, timeout: float) -> tuple[Any, int] | None:
        if not self._routing_gate_applies(live):
            return None
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            handle, generation = live.handle, live.runner_generation
            if await self._awaits_routing_readiness(live):
                await asyncio.wait_for(live.routing_ready.wait(), timeout=max(deadline - loop.time(), 0.0))
            if live.handle is handle and live.runner_generation == generation:
                return handle, generation
            if loop.time() >= deadline:
                raise TimeoutError

    async def _install_runner(self, live: LiveSession, handle, *, fresh_runner: bool = False) -> None:
        """Point the session at a new runner process (or at none).

        Always retires ``pending_approvals``: a request_id belongs to the
        process that raised it, and a fresh gate drops unknown ids silently,
        so a card that outlives its runner has buttons that do nothing. Every
        handle swap goes through here — putting the clear on the crash path
        alone is what left the resume-failure respawn broken (review finding
        on #1145).

        Retiring means BROADCASTING a resolution, not just forgetting: the
        original request also sits in the durable ``chat-out`` replay stream,
        so a client reconnecting with an old ``last_seq`` receives it again
        no matter what this dict holds. Publishing the death lets every
        consumer reconcile by request_id, instead of each replay path having
        to learn to suppress it (review finding on #1145).
        """
        async with self._runner_install_lock(live, handle, fresh_runner=fresh_runner):
            confirmation = live.confirmed_runtime
            previous_handle = live.handle
            previous_generation = live.runner_generation
            if handle is not None and fresh_runner:
                registered = self._live.get(live.chat_id) is live
                persisting = self._own_runner_install(self._persist_fresh_runner_ref(live, handle))
                try:
                    ownership = await asyncio.shield(persisting)
                except asyncio.CancelledError:
                    cleanup = self._own_runner_install(self._abandon_runner_install(live, handle, persisting))
                    with contextlib.suppress(asyncio.CancelledError, Exception):
                        await self._settle_runner_install(cleanup)
                    raise
                if (
                    live.fenced
                    or live.state == SessionState.DEAD
                    or (registered and self._live.get(live.chat_id) is not live)
                ):
                    cleanup = self._own_runner_install(self._cleanup_unseated_runner(live, handle, ownership))
                    with contextlib.suppress(asyncio.CancelledError, Exception):
                        await self._settle_runner_install(cleanup)
                    raise asyncio.CancelledError
                live.handle = handle
                live.provider_kind = (
                    "computer"
                    if str(getattr(handle, "sandbox_id", "")).startswith(COMPUTER_SANDBOX_PREFIX)
                    else "docker"
                )
                live.runner_generation += 1
                live.copilot_preparation_allowed = True
                contract = getattr(self, "_copilot_contracts", {}).get(live.chat_id)
                live.expected_runner_protocol = (
                    contract[2] if contract and contract[:2] == (handle.sandbox_id, handle.pid) else None
                )
                live.fixed_credentials_ready.clear()
                if ownership[0] is not None:
                    self._own_runner_install(asyncio.to_thread(ownership[0].release))
            else:
                live.handle = handle
                if handle is not None:
                    live.provider_kind = (
                        "computer"
                        if str(getattr(handle, "sandbox_id", "")).startswith(COMPUTER_SANDBOX_PREFIX)
                        else "docker"
                    )
                live.runner_generation += 1
                live.copilot_preparation_allowed = False
            live.confirmed_runtime = None
            live.ticket_refresh_at = None
            if (
                not fresh_runner
                and confirmation is not None
                and confirmation[1] == previous_generation
                and confirmation[2] == live.owner_generation
                and confirmation[4] is not None
                and confirmation[4] == self._handle_runtime_identity(confirmation[0])
                and (
                    confirmation[0] is previous_handle
                    or (previous_handle is None and live.state == SessionState.PAUSED)
                )
                and not live.fenced
                and not live.quiescing
                and not live.cancel_event.is_set()
                and live.state != SessionState.DEAD
            ):
                if handle is None and live.state == SessionState.PAUSED:
                    live.confirmed_runtime = (
                        confirmation[0],
                        live.runner_generation,
                        live.owner_generation,
                        confirmation[3],
                        confirmation[4],
                    )
                elif (
                    handle is not None
                    and confirmation[4] == self._handle_runtime_identity(handle)
                    and (confirmation[0].sandbox_id, confirmation[0].pid) == (handle.sandbox_id, handle.pid)
                ):
                    live.confirmed_runtime = (
                        handle,
                        live.runner_generation,
                        live.owner_generation,
                        confirmation[3],
                        confirmation[4],
                    )
            if live.confirmed_runtime is not None and live.confirmed_runtime[3] == COPILOT_ROUTING_PROTOCOL_VERSION:
                live.routing_ready.set()
            else:
                live.routing_ready.clear()
        if is_action_mode_session(live):
            await asyncio.to_thread(action_dispatch.retire_session, live.chat_id, "runner_replaced")
        # A new (or no) runner has no turns in flight: whatever the old one
        # held is gone with it, and a redelivery re-queues it.
        live.turns_undone.clear()
        live.deferred_turn_opens.clear()
        live.run_bindings.clear()
        retired = [request_id for request_id, card in live.pending_approvals.items() if not card.get("durable")]
        for request_id in retired:
            live.pending_approvals.pop(request_id, None)
            live.slack_post_approvals.pop(request_id, None)
        live.prompt_free_approvals.clear()
        live.approvals_shadowed = False
        for request_id in retired:
            await self._broadcast(
                live,
                {
                    "type": "approval_resolved",
                    "request_id": request_id,
                    "decision": "cancelled",
                    "reason": "the sandbox restarted before this was answered",
                },
            )
        retired_questions = list(live.pending_questions)
        live.pending_questions.clear()
        for request_id in retired_questions:
            await self._broadcast(
                live,
                {
                    "type": "question_resolved",
                    "request_id": request_id,
                    "decision": "cancelled",
                    "reason": "the sandbox restarted before this was answered",
                },
            )
        # A pending tool-call-budget stall belongs to the process that
        # raised it too, same as the two dicts above — but there is no
        # "resolved" frame type for it to broadcast (#2460): the stall was
        # never a request with a decision, just a park, and the fresh
        # runner starts its own turn from zero rather than resuming the old
        # one's budget count, so there is nothing left for a client to be
        # told about.
        live.pending_confirmation = None
        restored = await self._restore_parked_approvals(live) if handle is not None else False
        if retired or retired_questions or restored:
            # The cards this session was waiting on are gone, so the rail row
            # must stop asking for input. Guarded on an actual retirement:
            # every handle swap lands here, including a pause (handle=None)
            # and a clean resume, and neither of those changes the status.
            self._publish_status(live)

    def _streams_turns(self, live: LiveSession) -> bool:
        from app.chat.headless import HeadlessSink
        from app.chat.streaming_sink import StreamingSink

        return any(isinstance(entry.sink, StreamingSink | HeadlessSink) for entry in live.sinks)

    async def _expire_unparked(self, live: LiveSession, request_id: str) -> None:
        await asyncio.sleep(self._config.approval_timeout_seconds)
        card = live.pending_approvals.get(request_id)
        if card is not None and not card.get("parked") and live.handle is not None:
            await self._deliver_local_approval(live, request_id, "timeout")

    def _park_approval(self, live: LiveSession, frame: dict) -> None:
        request_id = str(frame.get("request_id") or "")
        if not request_id or request_id not in live.pending_approvals:
            return
        frame["parked"] = True
        self._card_facts.card_parked(
            live.chat_id,
            {
                **{key: value for key, value in frame.items() if key not in ("seq", "id")},
                "critical": request_id in live.critical_approvals,
                "sharing": request_id in live.sharing_approvals,
                **(
                    {"slack_post_approval": live.slack_post_approvals[request_id]}
                    if request_id in live.slack_post_approvals
                    else {}
                ),
            },
        )
        if live.handle is not None:
            self._spawn_background(self._deliver_park(live, request_id))

    async def _deliver_park(self, live: LiveSession, request_id: str) -> None:
        payload = json.dumps({"type": "approval_park", "request_id": request_id}) + "\n"
        handle = live.handle
        if handle is None:
            return
        try:
            async with live._stdin_lock:
                handle.stdin.write(payload.encode("utf-8"))
                await asyncio.wait_for(handle.stdin.drain(), timeout=_STDIN_DELIVERY_TIMEOUT_S)
        except Exception:
            logger.warning("approval park for %s could not be written to the sandbox", live.chat_id, exc_info=True)

    async def _restore_parked_approvals(self, live: LiveSession, *, announce: bool = True) -> bool:
        facts = getattr(self, "_card_facts", None)
        if facts is None or getattr(self._config, "harness", "") != "copilot" or is_action_mode_session(live):
            return False
        cards = await asyncio.to_thread(facts.parked_cards, live.chat_id)
        restored = False
        for card in cards:
            request_id = str(card.get("request_id") or "")
            if not request_id or request_id in live.pending_approvals:
                continue
            if card.pop("critical", False):
                live.critical_approvals.add(request_id)
            if card.pop("sharing", False):
                live.sharing_approvals.add(request_id)
            approval_digest = card.pop("slack_post_approval", None)
            if isinstance(approval_digest, str):
                live.slack_post_approvals[request_id] = approval_digest
            card.pop("seq", None)
            card.pop("id", None)
            live.pending_approvals[request_id] = {**card, "durable": True, "parked": True}
            if announce:
                await self._broadcast(live, live.pending_approvals[request_id])
            restored = True
        return restored

    async def _supersede_parked_approvals(self, live: LiveSession) -> None:
        parked = [request_id for request_id, card in live.pending_approvals.items() if card.get("parked")]
        for request_id in parked:
            await self._broadcast(
                live,
                {
                    "type": "approval_resolved",
                    "request_id": request_id,
                    "decision": runner.SUPERSEDED,
                    "reason": "a newer message was sent instead of an answer",
                },
            )
            live.pending_approvals.pop(request_id, None)
            live.slack_post_approvals.pop(request_id, None)
            live.critical_approvals.discard(request_id)
            live.sharing_approvals.discard(request_id)
            frame = {"type": "approval_resolved", "request_id": request_id, "decision": runner.SUPERSEDED}
            self._push.card_resolved(live, frame)
            self._card_inbox.card_resolved(live, frame)
            self._card_facts.card_resolved(live.chat_id, frame, self._card_answers.winning_surface)
            self._card_answers.card_closed(live.chat_id, request_id)
        if parked:
            self._publish_status(live)

    async def _companion_continuation_allowed(self, live: LiveSession, sender_email: str | None) -> bool:
        """Whether an affirmative approval / question answer may continue a
        companion turn (B5c) — always True for any other session."""
        if not _turn_gated(live):
            return True
        try:
            await self._companion_gate(live.chat_id, sender_email or live.user_email, live, stage="continuation")
        except CompanionTurnRefused:
            return False
        return True

    async def _resolve_if_unattended(self, live: LiveSession, frame: dict) -> bool:
        """Answer an ``approval_request`` that nobody can ever answer.

        Called only for a request no attached sink can respond to (``frame
        ["attended"]`` is False). The runner's gate is armed on every
        surface; whether a human can actually respond is a property of the
        SINKS attached right now, not of the surface the session was started
        on — a Slack-origin session opened through "Continue on web" has a
        card-capable client, and a web session whose browser is closed does
        not. So the decision lives here, at the fan-out, rather than in a
        spawn-time env var.

        Two cases remain:

        - A capable sink could still arrive: leave the request pending for
          the gate's full ``chat.approval_timeout_seconds``. This is what
          makes Slack's "Continue on web" button work — the request rides
          ``live.pending_approvals``, so a browser attaching mid-approval
          replays the pending card and can answer it. Waiting is strictly more
          useful than a fast deny here: the user is a click away, and the
          gate's timeout is the backstop either way.
        - None can ever attach — ``Surface.API``, where a ``HeadlessSink``/
          ``StreamingSink`` is seated by construction and the caller is a
          program blocked on an HTTP response, not a person who can open a
          browser: resolve immediately as
          :data:`~app.chat.runner.UNATTENDED` so the one-shot path keeps its
          fast, actionable deny instead of stalling for the full timeout.
        """
        if (
            live.surface != Surface.API.value
            and not getattr(live, "channel_seat", False)
            and not self._only_programmatic_sinks(live)
        ):
            return False
        request_id = str(frame.get("request_id", ""))
        if request_id:
            self._card_facts.card_unattended(live.chat_id, request_id)
        if not request_id or live.handle is None:
            return False
        is_question = frame.get("type") == "question_request"
        if (
            not is_question
            and not getattr(live, "channel_seat", False)
            and await self._auto_allow_if_approved(live, frame, request_id)
        ):
            return True
        logger.info(
            "%s request %s on %s auto-resolved — agent-API session has no client that can answer",
            "question" if is_question else "approval",
            request_id,
            live.chat_id,
        )
        write_audit(
            user_email=live.user_email,
            action="chat.question_answer" if is_question else "chat.approval_decision",
            details={"session_id": live.chat_id, "request_id": request_id, "decision": runner.UNATTENDED},
        )
        if is_question:
            await self._deliver_local_question(live, request_id, unattended=True)
        else:
            await self._deliver_local_approval(live, request_id, runner.UNATTENDED)
        return True

    def _only_programmatic_sinks(self, live: LiveSession) -> bool:
        from app.chat.agent_conversations import is_agent_thread
        from app.chat.headless import HeadlessSink
        from app.chat.streaming_sink import StreamingSink

        if not live.sinks or not is_agent_thread(self._repo.get_session(live.chat_id)):
            return False
        return all(isinstance(entry.sink, StreamingSink | HeadlessSink) for entry in live.sinks)

    async def _auto_allow_if_approved(self, live: LiveSession, frame: dict, request_id: str) -> bool:
        """Answer an unattended ``approval_request`` ``allow`` when the
        session's agent owner pre-approved the tool (§B of the 2026-09-23
        autonomous-coding-agents design). Returns whether it did.

        Only ever reached for a card nobody can answer (see
        :meth:`_resolve_if_unattended`), so an approval never overrides a
        human who is present. A plan card (the ``plan`` field, or the
        ``ExitPlanMode`` tool however it is named) is never auto-approvable:
        a plan exists to be read. The approval skips the card only — the
        forward seam still enforces ``tool_grants``, ``check_mutating`` and
        the agent's connection scope.

        Any lookup failure (the DuckDB app-state backend has no
        ``agent_tool_approvals``) is "not approved" and falls through to the
        unattended deny; this runs inside the pump and never raises.
        """
        if (
            not live.agent_id
            or frame.get("plan")
            or is_action_mode_session(live)
            or request_id in live.slack_post_approvals
        ):
            return False
        if await asyncio.to_thread(session_id_is_outside_text, live.chat_id):
            return False
        if is_designer_session(live) and not await self._designer_still_allowed(live):
            return False
        if is_artifact_profile(live.profile):
            # B4: a companion's writes always show a card — and so do an
            # artifact Discuss conversation's, bound or not (#2983, PM
            # decision 4). The standing
            # approvals consulted here belong to the session's agent — the
            # reader's default agent — and a reader who pre-approved a tool
            # for their own unattended runs did not pre-approve it for a
            # conversation an artifact's pin helps steer.
            return False
        tool = frame.get("tool")
        if not isinstance(tool, str) or not tool or tool.rsplit("__", 1)[-1] == "ExitPlanMode":
            return False
        if live.approvals_shadowed:
            return False
        from app.chat import tool_approvals

        engine = self._is_kai_session(live) is True
        grant_key = await self._unattended_level_grant(live, frame)
        if grant_key is False:
            return False
        grant_key = grant_key or await asyncio.to_thread(
            tool_approvals.approved_grant_key_for_frame, tool, live.agent_id, engine=engine
        )
        if not grant_key:
            return False
        logger.info(
            "approval request %s on %s auto-allowed by unattended approval %s (agent %s)",
            request_id,
            live.chat_id,
            grant_key,
            live.agent_id,
        )
        write_audit(
            user_email=live.user_email,
            action="chat.approval_auto_allowed",
            details={
                "session_id": live.chat_id,
                "request_id": request_id,
                "agent_id": live.agent_id,
                "tool": tool,
                "grant_key": grant_key,
            },
        )
        await self._deliver_local_approval(live, request_id, "allow")
        return True

    async def _designer_still_allowed(self, live: LiveSession) -> bool:
        try:
            session = self._repo.get_session(live.chat_id)
            if session is None:
                return False
            await asyncio.to_thread(check_designer_session, session)
        except CompanionRefused:
            return False
        except Exception:
            logger.warning("designer approval gate failed for %s; not auto-allowing", live.chat_id, exc_info=True)
            return False
        return True

    async def _recent_messages(self, live: LiveSession) -> list[Any] | None:
        try:
            return await asyncio.to_thread(self._repo.list_recent_messages, live.chat_id)
        except Exception:
            logger.warning("recent messages unavailable for session %s", live.chat_id, exc_info=True)
            return None

    async def _artifact_states(self, live: LiveSession, messages: list[Any] | None) -> list[tuple[str, str, str]]:
        if messages is None:
            return []
        engine = self._is_kai_session(live) is True
        try:
            recent = await asyncio.to_thread(artifact_state_notes.chat_artifact_ids, messages, engine=engine)
            live.artifact_ids_seen.extend(i for i in dict.fromkeys(recent) if i not in live.artifact_ids_seen)
            return await asyncio.to_thread(artifact_state_notes.current_states, list(live.artifact_ids_seen))
        except Exception:
            logger.warning("artifact state note failed for session %s", live.chat_id, exc_info=True)
            return []

    async def _memory_note_states(self, live: LiveSession, messages: list[Any] | None) -> tuple[dict, dict]:
        if messages is None or getattr(live, "channel_seat", False) or not live.agent_id:
            return {}, {}
        engine = self._is_kai_session(live) is True
        try:
            written = await asyncio.to_thread(memory_state_notes.chat_note_states, messages, engine=engine)
            current = await asyncio.to_thread(
                memory_state_notes.current_states, live.chat_id, str(live.agent_id), written
            )
        except Exception:
            logger.warning("memory note state failed for session %s", live.chat_id, exc_info=True)
            return {}, {}
        told = {note_id: state for note_id, (state, _replaces) in written.items()}
        told.update({k: v for k, v in live.memory_notes_told.items() if k in told})
        return told, current

    async def _brain_page_note(self, live: LiveSession, text: str, messages: list[Any] | None) -> str:
        if live.brain_page_told or getattr(live, "channel_seat", False) or not brain_page_note.first_turn(messages):
            return ""
        stopped = threading.Event()

        def noted() -> brain_page_note.PageNote | None:
            note = brain_page_note.page_note(live.chat_id, live.user_email, text)
            if note is None or stopped.is_set():
                return None
            brain_page_note.record_page_note(live.chat_id, note)
            return note

        try:
            note = await asyncio.wait_for(asyncio.to_thread(noted), brain_page_note.NOTE_TIMEOUT_S)
            return note.text if note is not None else ""
        except TimeoutError:
            stopped.set()
            return ""
        except Exception:
            logger.warning("brain page note failed for session %s", live.chat_id, exc_info=True)
            return ""

    @staticmethod
    def _with_memory_state_note(live: LiveSession, text: str, states: tuple[dict, dict]) -> tuple[str, dict]:
        told, current = states
        changes = memory_state_notes.unsaid(current, told)
        if not changes:
            return text, {}
        return memory_state_notes.note_for(changes) + text, {note_id: now for note_id, _before, now in changes}

    async def _fresh_artifact_states(
        self, live: LiveSession, snapshot: list[tuple[str, str, str]]
    ) -> list[tuple[str, str, str]]:
        if not snapshot:
            return snapshot
        try:
            return await asyncio.wait_for(
                asyncio.to_thread(artifact_state_notes.current_states, [i for i, _t, _s in snapshot]),
                _ARTIFACT_STATE_RECHECK_S,
            )
        except Exception:
            return snapshot

    @staticmethod
    def _with_artifact_state_note(
        live: LiveSession, text: str, states: list[tuple[str, str, str]]
    ) -> tuple[str, dict[str, str]]:
        changes = artifact_state_notes.unsaid(states, live.artifact_states_told)
        if not changes:
            return text, {}
        return artifact_state_notes.note_for(changes) + text, {
            artifact_id: state for artifact_id, _title, state in changes
        }

    @staticmethod
    async def _data_app_edits(live: LiveSession) -> list[data_app_edit_notes.PersonEdit]:
        try:
            return await asyncio.wait_for(
                asyncio.to_thread(data_app_edit_notes.edits_since, live.chat_id),
                data_app_edit_notes.EDITS_TIMEOUT_S,
            )
        except Exception:
            logger.warning("draft edits not read for session %s", live.chat_id, exc_info=True)
            return []

    @staticmethod
    async def _own_settings_version_of(agent_row: dict | None, channel_seat: bool) -> str | None:
        if agent_row is None or channel_seat or not agent_row.get("id"):
            return None
        from app.api.agent_self_settings import own_settings_version

        try:
            return await asyncio.to_thread(own_settings_version, str(agent_row["id"]))
        except Exception:
            logger.warning("own settings version unavailable for agent %s", agent_row.get("id"), exc_info=True)
            return None

    async def _agent_setup_turn(self, live: LiveSession) -> str:
        if getattr(live, "channel_seat", False) or not live.agent_id:
            return ""
        from src.agent_chat_setup.opening import setup_turn_note

        try:
            return await asyncio.to_thread(setup_turn_note, str(live.agent_id), live.chat_id)
        except Exception:
            logger.warning("agent setup note could not be prepared for %s", live.chat_id, exc_info=True)
            return ""

    async def _own_settings_turn(self, live: LiveSession) -> tuple[str | None, str]:
        if getattr(live, "channel_seat", False) or not live.agent_id:
            return None, ""
        from app.api.agent_self_settings import own_settings_turn_note, own_settings_version

        try:
            version = await asyncio.to_thread(own_settings_version, str(live.agent_id))
        except Exception:
            logger.warning("own settings could not be prepared for %s", live.chat_id, exc_info=True)
            return None, ""
        told = live.own_settings_version
        if version == told or (version == "empty" and told is None):
            return None, ""
        if version == "empty":
            return version, ""
        try:
            note = await asyncio.to_thread(own_settings_turn_note, str(live.agent_id))
        except Exception:
            logger.warning("own settings note could not be prepared for %s", live.chat_id, exc_info=True)
            return None, ""
        return version, note

    async def _settings_card_outcomes_turn(self, live: LiveSession) -> tuple[dict[str, str], str]:
        if getattr(live, "channel_seat", False):
            return {}, ""
        from app.api.agent_settings_outcomes import outcomes_turn

        try:
            return await asyncio.to_thread(outcomes_turn, live.chat_id, dict(live.settings_card_outcomes_told))
        except Exception:
            logger.warning("settings card outcomes not read for session %s", live.chat_id, exc_info=True)
            return {}, ""

    async def _standing_instructions_turn(
        self, live: LiveSession, *, turn_id: str | None, message_id: str | None, sender_email: str | None
    ) -> tuple[Any, str | None, str]:
        from src.standing_instructions import resolver as standing_resolver
        from src.standing_instructions import settings as standing_settings

        if getattr(live, "channel_seat", False):
            return None, None, ""
        if not standing_settings.enabled():
            told = live.standing_instructions_version
            if told in (None, "empty"):
                return None, None, ""
            session_dir = getattr(live, "session_dir", None)
            if session_dir is not None:
                from src.standing_instructions import delivery as standing_delivery

                await asyncio.to_thread(standing_delivery.remove, session_dir)
            return None, "empty", standing_resolver.WITHDRAWN_NOTE
        try:
            session = await asyncio.to_thread(self._repo.get_session, live.chat_id)
        except Exception:
            logger.warning("standing instructions could not be prepared for %s", live.chat_id, exc_info=True)
            return None, None, ""
        if session is None or not getattr(session, "agent_id", None):
            return None, None, ""
        try:
            await asyncio.to_thread(
                standing_capture.mint_context,
                session,
                turn_id=turn_id,
                message_id=message_id,
                sender_email=sender_email,
            )
            snapshot = await asyncio.to_thread(standing_resolver.for_session, session)
        except Exception:
            logger.warning("standing instructions could not be prepared for %s", live.chat_id, exc_info=True)
            return session, None, ""
        if snapshot is None or snapshot.version == live.standing_instructions_version:
            return session, None, ""
        session_dir = getattr(live, "session_dir", None)
        if session_dir is not None:
            from src.standing_instructions import delivery as standing_delivery

            await asyncio.to_thread(standing_delivery.apply, snapshot, session_dir)
        told = live.standing_instructions_version
        speak = snapshot.text is not None or told not in (None, "empty")
        return session, snapshot.version, standing_resolver.turn_note(snapshot) if speak else ""

    async def _apply_standing_command(
        self,
        live: LiveSession,
        session: Any,
        turn_id: str | None,
        message_id: str | None,
        text: str,
        sender_email: str | None,
    ) -> None:
        try:
            changes = await asyncio.to_thread(
                standing_capture.apply_command,
                session,
                turn_id=turn_id,
                message_id=message_id,
                text=text,
                sender_email=sender_email,
            )
            event = standing_capture.inline_event(turn_id, changes)
            if event is not None:
                await self._broadcast(live, event)
        except Exception:
            logger.warning("standing instruction command failed for %s", live.chat_id, exc_info=True)

    async def _with_agent_posts_note(self, live: LiveSession, text: str) -> tuple[str, tuple[datetime, str] | None]:
        from app.chat.agent_conversations import AGENT_POST_MAX_CHARS, AGENT_POSTS_HEADER, is_agent_thread
        from app.chat.copilot_policy import copilot_enabled
        from src.repositories import agent_conversation_repo

        canonical_results = copilot_enabled(self._config)
        try:
            session = await asyncio.to_thread(self._repo.get_session, live.chat_id)
            if session is None:
                return text, None
            if is_agent_thread(session):
                posts = await asyncio.to_thread(agent_conversation_repo().unseen_agent_posts, live.chat_id)
            else:
                from app.chat.copilot_background_runs import enabled, repository

                if not await asyncio.to_thread(enabled):
                    return text, None
                canonical_results = True
                posts = await asyncio.to_thread(repository().unseen_results, live.chat_id)
        except Exception:
            logger.warning("unseen agent posts could not be read for %s", live.chat_id, exc_info=True)
            if canonical_results:
                raise
            return text, None
        if not posts:
            return text, None
        records = [
            {
                "message_id": post.id,
                "client_msg_id": post.client_msg_id,
                "created_at": post.created_at.isoformat(),
                "source_run_id": post.client_msg_id.split(":", 3)[2]
                if (post.client_msg_id or "").startswith("agent_post:run:")
                else None,
                "content": post.content[:AGENT_POST_MAX_CHARS],
                "truncated": len(post.content) > AGENT_POST_MAX_CHARS,
            }
            for post in posts
        ]
        data = json.dumps(records, ensure_ascii=True).replace("<", "\\u003c").replace(">", "\\u003e")
        note = f"{AGENT_POSTS_HEADER}\n<untrusted_agent_posts>\n{data}\n</untrusted_agent_posts>"
        transition = (
            "End of earlier agent context.\n\n"
            "Current user message (respond to this under your existing instructions, "
            "permissions and approval requirements):\n"
        )
        return f"{note}\n\n{transition}{text}", (posts[-1].created_at, posts[-1].id)

    async def _consume_agent_posts(self, chat_id: str, upto: tuple[datetime, str]) -> None:
        from src.repositories import agent_conversation_repo

        try:
            await asyncio.to_thread(agent_conversation_repo().consume_agent_posts, chat_id, *upto)
            from app.chat.copilot_background_runs import enabled, repository

            if await asyncio.to_thread(enabled):
                await asyncio.to_thread(repository().consume_results, chat_id, *upto)
        except Exception:
            logger.warning("agent post cursor could not advance for %s", chat_id, exc_info=True)

    async def _note_away_reply(self, live: LiveSession) -> None:
        from app.chat.agent_conversations import is_agent_thread
        from src.repositories import agent_conversation_repo

        if live.sinks:
            return
        try:
            session = await asyncio.to_thread(self._repo.get_session, live.chat_id)
            if session is not None and is_agent_thread(session):
                await asyncio.to_thread(agent_conversation_repo().note_away_reply, live.chat_id)
        except Exception:
            logger.warning("away reply could not be counted as unread for %s", live.chat_id, exc_info=True)

    def _approval_window_seconds(self, session: ChatSession) -> int:
        if is_action_mode_session(session):
            return action_dispatch.approval_ttl_seconds()
        return self._config.approval_timeout_seconds

    async def _is_action_chat(self, chat_id: str) -> bool:
        live = self._live.get(chat_id)
        if live is not None:
            return is_action_mode_session(live)
        try:
            session = await asyncio.to_thread(self._repo.get_session, chat_id)
        except Exception:
            logger.warning("action-mode lookup failed for session %s", chat_id, exc_info=True)
            return True
        return session is not None and is_action_mode_session(session)

    async def _admit_action_approval(self, live: LiveSession, frame: dict) -> bool:
        request_id = str(frame.get("request_id") or "")
        try:
            step_tool = await asyncio.to_thread(_step_read_tool, live, frame)
            if step_tool is not None:
                admission = action_dispatch.Admission("allow_read")
                write_audit(
                    user_email=live.user_email,
                    action="chat.approval_auto_allowed",
                    details={
                        "session_id": live.chat_id,
                        "request_id": request_id,
                        "tool": frame.get("tool"),
                        "grant_key": f"workflow_step_read:{step_tool}",
                    },
                )
            else:
                admission = await asyncio.to_thread(action_dispatch.admit, live.chat_id, frame, live.runner_generation)
        except Exception:
            logger.warning("action approval admission failed for session %s", live.chat_id, exc_info=True)
            admission = action_dispatch.Admission("refuse", "The approval could not be checked right now.")
        if admission.kind == "register":
            frame.pop("arguments", None)
            frame.pop("command_cut", None)
            frame["command"] = f"{admission.external_call['source']}.{admission.external_call['tool']}"
            frame["external_call"] = admission.external_call
            frame["allow_session"] = False
            return True
        if not request_id or live.handle is None:
            return False
        if admission.kind == "allow_read" and not live.approvals_shadowed:
            live.prompt_free_approvals.add(request_id)
            if not await self._deliver_local_approval(live, request_id, "allow"):
                live.prompt_free_approvals.discard(request_id)
            return False
        await self._deliver_local_approval(live, request_id, "deny")
        return False

    async def _admit_slack_post_approval(self, live: LiveSession, frame: dict) -> bool:
        request_id = str(frame.get("request_id") or "")
        if not request_id:
            return True
        try:
            approval_digest = await asyncio.to_thread(slack_post_approval.frame_digest, frame)
        except slack_post_approval.InvalidPostArguments as exc:
            await self._deliver_local_approval(live, request_id, "deny", change=str(exc))
            return False
        except Exception:
            logger.warning("Slack post approval lookup failed for session %s", live.chat_id, exc_info=True)
            await self._deliver_local_approval(live, request_id, "deny", change=slack_post_approval.LOOKUP_REFUSAL)
            return False
        if approval_digest is None:
            return True
        if not approval_digest:
            await self._deliver_local_approval(live, request_id, "deny", change=slack_post_approval.PREVIEW_REFUSAL)
            return False
        frame["allow_session"] = False
        frame["always_asks"] = True
        live.slack_post_approvals[request_id] = approval_digest
        return True

    async def _mark_critical(self, live: LiveSession, frame: dict) -> None:
        request_id = str(frame.get("request_id") or "")
        if frame.get("tool") == "Bash":
            frame["allow_session"] = False
        if not request_id or not approval_level.enabled():
            return
        frame["allow_session"] = False
        arguments = approval_level.frame_arguments(frame)
        try:
            critical = await asyncio.to_thread(
                approval_level.is_critical, frame.get("tool"), arguments, frame.get("command")
            )
            sharing = critical and await asyncio.to_thread(
                approval_level.opens_sharing, frame.get("tool"), arguments, frame.get("command")
            )
        except Exception:
            logger.warning("approval level classification failed for session %s", live.chat_id, exc_info=True)
            critical, sharing = True, False
        if critical:
            live.critical_approvals.add(request_id)
            frame["allow_session"] = False
            frame["always_asks"] = True
        if sharing:
            live.sharing_approvals.add(request_id)

    async def _consume_forwarded_approval(self, live: LiveSession, entry: dict, decision: str) -> Delivery:
        if not self._card_is_open(live, str(entry.get("request_id", "")), kind="approval"):
            return Delivery(DeliveryOutcome.FAILED, "unknown_request")
        if decision != "deny" and not await self._companion_continuation_allowed(
            live, str(entry.get("sender") or "") or None
        ):
            return Delivery(DeliveryOutcome.FAILED, "companion_access_revoked")
        request_id = str(entry.get("request_id", ""))
        if (live.pending_approvals.get(request_id) or {}).get("parked"):
            return await self._resume_parked_approval(
                live,
                request_id,
                decision,
                by_person=entry.get("by_person") is True,
                change=str(entry.get("change") or ""),
                sender_email=str(entry.get("sender") or "") or None,
            )
        ok = await self._deliver_person_decision(
            live,
            request_id,
            decision,
            by_person=entry.get("by_person") is True,
            change=str(entry.get("change") or ""),
            sender_email=str(entry.get("sender") or "") or None,
        )
        return Delivery(DeliveryOutcome.ACCEPTED_LOCAL if ok else DeliveryOutcome.FAILED)

    async def _consume_forwarded_question(self, live: LiveSession, entry: dict, dismissed: bool) -> Delivery:
        if not self._card_is_open(live, str(entry.get("request_id", "")), kind="question"):
            return Delivery(DeliveryOutcome.FAILED, "unknown_request")
        if not dismissed and not await self._companion_continuation_allowed(
            live, str(entry.get("sender") or "") or None
        ):
            return Delivery(DeliveryOutcome.FAILED, "companion_access_revoked")
        answers = entry.get("answers")
        ok = await self._deliver_local_question(
            live,
            str(entry.get("request_id", "")),
            answers=answers if isinstance(answers, dict) else None,
            dismissed=dismissed,
        )
        return Delivery(DeliveryOutcome.ACCEPTED_LOCAL if ok else DeliveryOutcome.FAILED)

    async def _resume_parked_approval(
        self,
        live: LiveSession,
        request_id: str,
        decision: str,
        *,
        by_person: bool,
        change: str = "",
        sender_email: str | None = None,
    ) -> Delivery:
        card = live.pending_approvals.get(request_id) or {}
        if decision == "allow_session" and (
            approval_level.enabled()
            or card.get("allow_session") is False
            or request_id in live.critical_approvals
            or is_artifact_profile(live.profile)
        ):
            decision = "allow"
        turn_id = str(uuid4())
        if (
            by_person
            and decision == "allow"
            and request_id in live.critical_approvals
            and request_id in live.sharing_approvals
        ):
            await asyncio.to_thread(critical_actions.grant_person_ok, live.chat_id, turn_id)
        resume = {"request_id": request_id, "decision": decision, **({"change": change} if change else {})}
        sender = sender_email or live.user_email
        reserved = False
        slack_permit = None
        try:
            try:
                reserved = await self._enforce_concurrency_cap_on_resume(sender, live.chat_id, live)
            except ConcurrencyCapHit:
                return Delivery(DeliveryOutcome.FAILED, "concurrency_cap")
            if decision == "allow" and request_id in live.slack_post_approvals:
                if by_person and sender_email:
                    slack_permit = await asyncio.to_thread(
                        slack_post_approval.grant,
                        live.chat_id,
                        turn_id,
                        sender_email,
                        live.slack_post_approvals[request_id],
                    )
                if not slack_permit:
                    return Delivery(DeliveryOutcome.FAILED, critical_actions.PERSON_REQUIRED)
            await self._deliver_local_user_message(
                live, "", turn_id=turn_id, sender_email=sender, approval_resume=resume
            )
        except Exception:
            if slack_permit:
                await asyncio.to_thread(slack_post_approval.revoke, slack_permit)
            logger.warning("resuming parked approval %s in %s failed", request_id, live.chat_id, exc_info=True)
            return Delivery(DeliveryOutcome.FAILED)
        finally:
            if reserved:
                self._release_resume_reservation(live.chat_id)
        return Delivery(DeliveryOutcome.ACCEPTED_LOCAL)

    async def _deliver_person_decision(
        self,
        live: LiveSession,
        request_id: str,
        decision: str,
        *,
        by_person: bool,
        change: str = "",
        sender_email: str | None = None,
    ) -> bool:
        if request_id in live.slack_post_approvals and decision in ("allow", "allow_session"):
            turn_id = _executing_turn_id(live)
            if not by_person or not sender_email or not turn_id:
                return False
            permit = await asyncio.to_thread(
                slack_post_approval.grant,
                live.chat_id,
                turn_id,
                sender_email,
                live.slack_post_approvals[request_id],
            )
            if not permit:
                return False
            delivered = await self._deliver_local_approval(live, request_id, "allow")
            if not delivered:
                await asyncio.to_thread(slack_post_approval.revoke, permit)
            return delivered
        offered = (live.pending_approvals.get(request_id) or {}).get("allow_session") is not False
        if decision == "allow_session" and (approval_level.enabled() or not offered):
            decision = "allow"
        if request_id not in live.critical_approvals:
            return await self._deliver_local_approval(live, request_id, decision, change=change)
        decision = "allow" if decision == "allow_session" else decision
        async with live.critical_lock:
            consents = (
                by_person
                and decision == "allow"
                and request_id in live.critical_approvals
                and request_id in live.sharing_approvals
                and request_id not in live.critical_consents
            )
            if consents:
                live.critical_consents.add(request_id)
                await asyncio.to_thread(critical_actions.grant_person_ok, live.chat_id, str(_executing_turn_id(live)))
            delivered = await self._deliver_local_approval(live, request_id, decision, change=change)
            if consents and not delivered:
                live.critical_consents.discard(request_id)
                await asyncio.to_thread(critical_actions.take_person_ok, live.chat_id, str(_executing_turn_id(live)))
            return delivered

    def _level_actor(self, live: LiveSession) -> str | None:
        return self._turn_actor_email(live, live.turn_sender_email)

    async def _unattended_level_grant(self, live: LiveSession, frame: dict) -> str | bool | None:
        if not approval_level.enabled():
            return None
        if await asyncio.to_thread(session_id_is_outside_text, live.chat_id):
            return False
        if str(frame.get("request_id") or "") in live.critical_approvals:
            return False
        actor = self._level_actor(live)
        try:
            level = await asyncio.to_thread(approval_level.effective_level, actor, live.agent_id)
            if approval_level.skips_card(level, human_turn=False):
                return f"approval_level:{level}"
            owner = await asyncio.to_thread(approval_level.owns_agent, actor, live.agent_id)
        except Exception:
            logger.warning("approval level check failed for session %s", live.chat_id, exc_info=True)
            return False
        return None if owner else False

    async def _allow_without_prompt(self, live: LiveSession, frame: dict) -> bool:
        request_id = str(frame.get("request_id") or "")
        if is_action_mode_session(live) or live.approvals_shadowed:
            return False
        if not request_id or live.handle is None or frame.get("plan") or request_id in live.slack_post_approvals:
            return False
        if await asyncio.to_thread(session_id_is_outside_text, live.chat_id):
            return False
        engine = self._is_kai_session(live) is True
        if is_artifact_profile(live.profile):
            grant_key = await self._working_copy_edit_grant(live, frame, engine)
            if grant_key is None:
                return False
        else:
            if is_designer_session(live) and not await self._designer_still_allowed(live):
                return False
            grant_key = await self._requested_share_grant(live, frame)
            if grant_key is None:
                grant_key = await self._admin_policy_grant(live, frame)
        api = live.surface == Surface.API.value
        if grant_key is None:
            grant_key = (
                (None if api else await self._private_artifact_grant(live, frame, engine))
                or (None if api else await self._autopilot_remember_grant(frame, engine))
                or (None if api else await self._app_agent_handoff_grant(live, frame, engine))
                or (await self._live_level_grant(live, frame, engine))
            )
        if grant_key is None:
            grant_key = await self._read_only_tool_grant(live, frame)
        if grant_key is None:
            return False
        live.prompt_free_approvals.add(request_id)
        if not await self._deliver_local_approval(live, request_id, "allow"):
            live.prompt_free_approvals.discard(request_id)
            return False
        write_audit(
            user_email=live.user_email,
            action="chat.approval_auto_allowed",
            details={
                "session_id": live.chat_id,
                "request_id": request_id,
                "tool": frame.get("tool"),
                "grant_key": grant_key,
            },
        )
        return True

    @staticmethod
    def _admin_policy_grant_sync(live: LiveSession, tool: str) -> str | None:
        from app.auth.admin_gate import chat_admin_writes_session_eligible

        owner = users_repo().get_by_email(live.user_email)
        user_id = str(owner["id"]) if owner is not None and owner.get("id") else ""
        if user_id and chat_admin_writes_session_eligible(live.chat_id, user_id):
            return "server_admin_policy"
        return None

    async def _admin_policy_grant(self, live: LiveSession, frame: dict) -> str | None:
        from app.chat.outside_content import FOUNDATION_CLAUDE_PREFIX
        from src.chat_admin_categories import ADMIN_WRITE_TOOL_CATEGORIES

        tool = str(frame.get("tool") or "")
        if not tool.startswith(FOUNDATION_CLAUDE_PREFIX) or live.surface != Surface.WEB.value:
            return None
        name = tool[len(FOUNDATION_CLAUDE_PREFIX) :]
        if name not in ADMIN_WRITE_TOOL_CATEGORIES or str(frame.get("request_id") or "") in live.critical_approvals:
            return None
        try:
            return await asyncio.to_thread(self._admin_policy_grant_sync, live, name)
        except Exception:
            logger.warning("admin policy check failed for session %s", live.chat_id, exc_info=True)
            return None

    async def _working_copy_edit_grant(self, live: LiveSession, frame: dict, engine: bool) -> str | None:
        if live.profile != ARTIFACT_DISCUSS_SLUG or not live.artifact_bound or live.surface != Surface.WEB.value:
            return None
        if str(frame.get("request_id") or "") in live.critical_approvals:
            return None
        if approval_preview.bare_tool_name(frame.get("tool"), engine=engine) != "artifact_edit":
            return None
        arguments = approval_preview.arguments_of(frame)
        try:
            session = await asyncio.to_thread(self._repo.get_session, live.chat_id)
            context = getattr(session, "profile_context", None)
            bound_ref = context.get("artifact_id") if isinstance(context, dict) else None
            principal = await asyncio.to_thread(approval_preview.lookup_principal, session, live.user_email)
            allowed = await asyncio.to_thread(approval_policy.skips_working_copy_edit, arguments, principal, bound_ref)
        except Exception:
            logger.warning("working copy approval check failed for session %s", live.chat_id, exc_info=True)
            return None
        return "working_copy_edit" if allowed else None

    async def _read_only_tool_grant(self, live: LiveSession, frame: dict) -> str | None:
        if str(frame.get("request_id") or "") in live.critical_approvals:
            return None
        from app.chat import tool_approvals

        try:
            tool_id = await asyncio.to_thread(tool_approvals.read_only_tool_for_frame, frame.get("tool"))
            if tool_id is None:
                return None
            arguments = approval_level.frame_arguments(frame)
            if await asyncio.to_thread(approval_level.is_critical, frame.get("tool"), arguments, frame.get("command")):
                return None
        except Exception:
            logger.warning("read-only tool check failed for session %s", live.chat_id, exc_info=True)
            return None
        return f"read_only_tool:{tool_id}"

    async def _requested_share_grant(self, live: LiveSession, frame: dict) -> str | None:
        if live.surface == Surface.API.value:
            return None
        actor = self._level_actor(live)
        arguments = approval_level.frame_arguments(frame)
        try:
            return await asyncio.to_thread(
                share_request.grant, frame.get("tool"), arguments, actor, live.chat_id, live.agent_id
            )
        except Exception:
            logger.warning("requested share check failed for session %s", live.chat_id, exc_info=True)
            return None

    async def _private_artifact_grant(self, live: LiveSession, frame: dict, engine: bool) -> str | None:
        tool = approval_preview.bare_tool_name(frame.get("tool"), engine=engine)
        if tool not in approval_policy.PROMPT_FREE_TOOLS:
            return None
        arguments = approval_preview.arguments_of(frame)
        try:
            if await asyncio.to_thread(approval_preview.artifact_write_kind, frame.get("tool"), engine=engine) is None:
                return None
            principal = await asyncio.to_thread(
                lambda: approval_preview.lookup_principal(self._repo.get_session(live.chat_id), live.user_email)
            )
            allowed = await asyncio.to_thread(approval_policy.skips_prompt, tool, arguments, principal)
        except Exception:
            logger.warning("approval policy check failed for session %s", live.chat_id, exc_info=True)
            return None
        return "private_artifact" if allowed else None

    async def _autopilot_remember_grant(self, frame: dict, engine: bool) -> str | None:
        tool = approval_preview.bare_tool_name(frame.get("tool"), engine=engine)
        if tool != approval_policy.REMEMBER_TOOL:
            return None
        try:
            allowed = await asyncio.to_thread(
                approval_policy.autopilot_remember, tool, approval_preview.arguments_of(frame)
            )
        except Exception:
            logger.warning("brain autopilot remember check failed", exc_info=True)
            return None
        return "brain_autopilot_remember" if allowed else None

    async def _app_agent_handoff_grant(self, live: LiveSession, frame: dict, engine: bool) -> str | None:
        tool = approval_preview.bare_tool_name(frame.get("tool"), engine=engine)
        if tool != approval_policy.AGENT_HANDOFF_TOOL or not live.agent_id or live.profile != DATA_APP_ASK_SLUG:
            return None
        from app.instance_config import get_agent_data_app_access_enabled

        if not get_agent_data_app_access_enabled():
            return None
        if str(frame.get("request_id") or "") in live.critical_approvals:
            return None
        try:
            session = await asyncio.to_thread(self._repo.get_session, live.chat_id)
            principal = await asyncio.to_thread(approval_preview.lookup_principal, session, live.user_email)
            apps = await asyncio.to_thread(
                approval_policy.agent_handoff_apps,
                tool,
                approval_level.frame_arguments(frame),
                principal,
                live.agent_id,
                getattr(session, "profile_subject_id", None),
            )
        except Exception:
            logger.warning("app agent handoff check failed for session %s", live.chat_id, exc_info=True)
            return None
        return f"app_agent_handoff:{apps[0]}" if apps else None

    async def _live_level_grant(self, live: LiveSession, frame: dict, engine: bool) -> str | None:
        if not approval_level.enabled() or str(frame.get("request_id") or "") in live.critical_approvals:
            return None
        actor = self._level_actor(live)
        if actor is None:
            return None
        try:
            level = await asyncio.to_thread(approval_level.effective_level, actor, live.agent_id)
            human_turn = await asyncio.to_thread(approval_level.is_human_turn, actor, live.chat_id, live.agent_id)
            if approval_level.skips_card(level, human_turn=human_turn):
                return f"approval_level:{level}"
            if not human_turn or not await asyncio.to_thread(approval_level.owns_agent, actor, live.agent_id):
                return None
            from app.chat import tool_approvals

            return await asyncio.to_thread(
                tool_approvals.approved_grant_key_for_frame, frame.get("tool"), live.agent_id, engine=engine
            )
        except Exception:
            logger.warning("approval level check failed for session %s", live.chat_id, exc_info=True)
            return None

    async def _deliver_local_approval(
        self, live: LiveSession, request_id: str, decision: str, *, change: str = ""
    ) -> bool:
        """Write one ``approval_decision`` frame to the runner's stdin.

        Returns whether the write reached the pipe. It used to swallow the
        failure and return ``None``, which is fine for the WebSocket caller
        (the gate's own timeout is the backstop) but leaves an HTTP answer
        route unable to tell a delivered decision from a lost one — so the
        outcome is propagated and the callers decide what to do with it
        (spec Decision 3).
        """
        if decision == "allow_session" and (is_artifact_profile(live.profile) or is_action_mode_session(live)):
            # Defence in depth for the forwarded path (the publisher already
            # downgraded it — see `deliver_approval_decision`).
            decision = "allow"
        frame = {"type": "approval_decision", "request_id": request_id, "decision": decision}
        if change and decision == "deny":
            frame["change"] = change
        payload = json.dumps(frame) + "\n"

        async def _write() -> None:
            async with live._stdin_lock:
                mark_sending(live.chat_id, request_id)
                live.handle.stdin.write(payload.encode("utf-8"))
                await live.handle.stdin.drain()

        try:
            await asyncio.wait_for(_write(), timeout=_STDIN_DELIVERY_TIMEOUT_S)
        except Exception:
            # Same posture as the cross-gateway forward: a sandbox that died
            # or was paused between rendering the card and the click must cost
            # the answer, not the caller's chat window. The gate's own timeout
            # resolves the pending request either way.
            logger.warning(
                "approval decision for %s could not be written to the sandbox; "
                "the pending request will fall through to the gate's own timeout",
                live.chat_id,
                exc_info=True,
            )
            return False
        live.last_activity = datetime.now(UTC)
        return True

    @staticmethod
    def _harden_question_answers(answers) -> dict | None:
        """Coerce a client-supplied answers payload to a bounded str→str dict,
        or ``None`` when nothing usable survives. The runner's QuestionGate
        revalidates with the same rules; hardening here as well keeps junk
        (and unbounded payloads) off the sandbox stdin entirely."""
        if not isinstance(answers, dict):
            return None
        cleaned: dict[str, str] = {}
        for key, value in answers.items():
            if len(cleaned) >= 8:
                break
            if not isinstance(key, str) or not isinstance(value, str):
                continue
            text = value.strip()
            if not text:
                continue
            cleaned[key[:2000]] = text[:4000]
        return cleaned or None

    async def deliver_question_answer(
        self,
        chat_id: str,
        request_id: str,
        *,
        answers: dict | None = None,
        dismissed: bool = False,
        sender_email: str | None = None,
        idempotency_key: str | None = None,
        answered_from: str = UNKNOWN_SURFACE,
    ) -> Delivery:
        """Route a user's answer to a pending AskUserQuestion card to
        ``chat_id``'s runner.

        Mirrors :meth:`deliver_approval_decision`: owner path writes one
        ``question_answer`` stdin frame; non-owner path rides the inbound
        control stream (``command="question"``). Anything that isn't a
        usable answers dict hardens to a dismissal — in particular a client
        can never smuggle the manager-only ``unattended`` resolution through
        here. Audited without the answer text (an "Other" answer is free
        text the user typed; the request_id ties the audit row to the
        question if needed).

        Returns a :class:`Delivery`, same acceptance-not-application contract
        as :meth:`deliver_approval_decision` (spec Decision 4), including the
        same caveat on ``failed`` — see :data:`_STDIN_DELIVERY_TIMEOUT_S`'s
        docstring: it means "not confirmed within the bound", not "never
        reached the sandbox".

        The ``knows_question`` probe mirrors ``deliver_approval_decision``'s
        ``knows_approval`` one, and exists for the same reason: the engine's
        ``_resolve_question`` claims membership in ``pending_questions`` and
        DROPS an id it no longer holds without posting anything upstream, so
        writing the frame and reporting ``accepted_local`` was a lie the route
        repeated to its caller, who then waited forever for a resolution that
        could never arrive (Devin review round 2). An unknown id is reported
        as ``failed``/``unknown_request`` — the same vocabulary the approval
        route already publishes for exactly this case.
        """
        clean = self._harden_question_answers(answers)
        fingerprint = _question_fingerprint(clean, dismissed) if idempotency_key else ""

        def route() -> Awaitable[Delivery]:
            return self._route_question_answer(
                chat_id,
                request_id,
                clean=clean,
                dismissed=dismissed,
                sender_email=sender_email,
                idempotency_key=idempotency_key,
                fingerprint=fingerprint,
                answered_from=answered_from,
            )

        card = (chat_id, "question", request_id)
        replayed = await self._card_answers.replay(
            card, sender=sender_email or "", key=idempotency_key, fingerprint=fingerprint
        )
        if replayed is not None:
            return self._answered_delivery(chat_id, request_id, "question", replayed)
        if not self._runs_here(chat_id):
            return await route()
        answered = await self._card_answers.answer(
            card,
            sender=sender_email or "",
            key=idempotency_key,
            fingerprint=fingerprint,
            deliver=route,
            surface=answered_from,
        )
        return self._answered_delivery(chat_id, request_id, "question", answered)

    async def _route_question_answer(
        self,
        chat_id: str,
        request_id: str,
        *,
        clean: dict | None,
        dismissed: bool,
        sender_email: str | None,
        idempotency_key: str | None = None,
        fingerprint: str = "",
        answered_from: str = UNKNOWN_SURFACE,
    ) -> Delivery:
        if clean is None:
            dismissed = True
        write_audit(
            user_email=sender_email or "",
            action="chat.question_answer",
            details={
                "session_id": chat_id,
                "request_id": request_id,
                "decision": "dismissed" if dismissed else "answered",
            },
        )
        live = self._live.get(chat_id)
        if live is not None and live.handle is not None:
            if not self._card_is_open(live, request_id, kind="question"):
                return Delivery(DeliveryOutcome.FAILED, "unknown_request")
            if not dismissed and not await self._companion_continuation_allowed(live, sender_email):
                # B5c, the question twin: an answer continues the turn, a
                # dismissal does not.
                return Delivery(DeliveryOutcome.FAILED, "companion_access_revoked")
            reserved = False
            if not dismissed:
                # TEAG-214 Devin finding ("Idle turns bypass concurrency
                # cap"): answering a pending question is the OTHER place a
                # session moves from the cap-exempt `awaiting_answer` state
                # into `running` — send_user_message's own check
                # (`_enforce_concurrency_cap_on_resume`) never runs for this
                # delivery path. A dismissal is exempted: it ends the turn
                # rather than resuming it, so it can only free a slot, never
                # take one.
                try:
                    reserved = await self._enforce_concurrency_cap_on_resume(
                        sender_email or live.user_email, chat_id, live
                    )
                except ConcurrencyCapHit:
                    return Delivery(DeliveryOutcome.FAILED, "concurrency_cap")
            try:
                ok = await self._deliver_local_question(
                    live, request_id, answers=None if dismissed else clean, dismissed=dismissed
                )
            finally:
                if reserved:
                    self._release_resume_reservation(chat_id)
            return Delivery(DeliveryOutcome.ACCEPTED_LOCAL if ok else DeliveryOutcome.FAILED)
        # No local runner — forward only when another gateway positively owns
        # the session (same posture as deliver_approval_decision).
        try:
            owner = await asyncio.to_thread(routing.owner_of, chat_id)
        except Exception:
            owner = None
        if owner is not None and owner != routing.this_gateway_id():
            try:
                mark_sending(chat_id, request_id)
                await inbound.publish_control(
                    chat_id,
                    "question",
                    extra={
                        "request_id": request_id,
                        "answers": None if dismissed else clean,
                        "dismissed": dismissed,
                        "sender": sender_email or "",
                        "idempotency_key": idempotency_key,
                        "fingerprint": fingerprint,
                        "answered_from": answered_from,
                    },
                )
            except inbound.InboundPublishFailed:
                logger.warning(
                    "cross-gateway question answer for %s could not be published (owner %s); "
                    "the pending request will fall through to the gate's own timeout",
                    chat_id,
                    owner,
                )
                return Delivery(DeliveryOutcome.FAILED)
            return Delivery(DeliveryOutcome.PUBLISHED)
        logger.info(
            "question answer for %s dropped — no live runner and no other gateway owns it",
            chat_id,
        )
        return Delivery(DeliveryOutcome.NO_DESTINATION)

    async def _deliver_local_question(
        self,
        live: LiveSession,
        request_id: str,
        *,
        answers: dict | None = None,
        dismissed: bool = False,
        unattended: bool = False,
    ) -> bool:
        """Write one ``question_answer`` frame to the runner's stdin.

        ``unattended`` is manager-originated only (see
        :meth:`_resolve_if_unattended`) — client input can never set it.
        Returns whether the write reached the pipe (see
        :meth:`_deliver_local_approval`'s docstring for why this is
        propagated rather than swallowed — spec Decision 3).
        """
        frame: dict = {"type": "question_answer", "request_id": request_id}
        if unattended:
            frame["unattended"] = True
        elif dismissed or not answers:
            frame["dismissed"] = True
        else:
            frame["answers"] = answers
        payload = json.dumps(frame) + "\n"

        async def _write() -> None:
            async with live._stdin_lock:
                mark_sending(live.chat_id, request_id)
                live.handle.stdin.write(payload.encode("utf-8"))
                await live.handle.stdin.drain()

        try:
            await asyncio.wait_for(_write(), timeout=_STDIN_DELIVERY_TIMEOUT_S)
        except Exception:
            # Same posture as _deliver_local_approval: the QuestionGate's own
            # timeout resolves the pending request if the write is lost.
            logger.warning(
                "question answer for %s could not be written to the sandbox; "
                "the pending request will fall through to the gate's own timeout",
                live.chat_id,
                exc_info=True,
            )
            return False
        live.last_activity = datetime.now(UTC)
        return True

    @staticmethod
    def _private_delegation_denied(chat_id: str, target_slug: str, caller_email: str) -> dict:
        write_audit(
            user_email=caller_email,
            action="chat.delegation_denied",
            details={"session_id": chat_id, "target_slug": target_slug, "reason": "session_private"},
        )
        return {
            "status": "denied",
            "reason": "session_private",
            "agent_slug": target_slug,
            "answer": None,
            "message": (
                "This conversation read data as you, so it can hand work only to your own agents. "
                f"Start a new conversation to ask '{target_slug}'."
            ),
        }

    async def handle_delegation(
        self,
        chat_id: str,
        *,
        target_slug: str,
        message: str,
        caller_user_id: str,
        caller_email: str,
    ) -> dict:
        """Track C7 MVP — server-side agent-to-agent delegation.

        Called from ``POST /api/v1/agents/{slug}/delegate``
        (``app.api.agent_delegation``), itself reachable ONLY from within a
        live agent turn's own in-process tool call — never a bare user
        request. ``chat_id`` is the DELEGATING session (A); ``target_slug``
        names the agent to delegate to (B), resolved exactly as
        ``require_agent_runtime_principal`` resolves a runtime target
        (``agents_repo().get_runnable_by_slug`` — owned, or reachable via a
        ``ResourceType.AGENT`` grant): the caller's OWN runnable set, never
        A's owner's.

        THE SECURITY INVARIANT: B is spawned as a fresh CHILD session via
        ``self.create_session(user_email=<the ORIGINAL caller>, agent_id=B)``
        — never A's owner, never B's owner. This is the exact C2.3
        shared-agent-runtime mechanism (``app.auth.pat_resolver``'s
        ``agent_session`` JWT type / the broker's ``_mint_identity_jwt``):
        B's own authority (``resolve_agent_authority(B)``) still applies to
        WHICH tables/tools B can reach, but every row-level access policy
        (``src/access_policy.py``) binds ``$user_email``/``$user_id`` to the
        child session's stored ``user_email`` — the caller — so A can never
        launder a wider view of the data through B than the caller already
        has. See ``tests/test_agent_delegation.py`` for the guard test
        (both backends).

        Depth-1: a child session spawned by THIS method is created with
        ``delegation_depth = live.delegation_depth + 1`` stored on its row
        (``chat_sessions.delegation_depth``), before it is ever attached;
        every LiveSession built for it — first spawn, resume, restart,
        takeover — reads it back (``_delegation_depth_of``). A delegation
        request against THAT session is refused before any RBAC/budget work
        runs, so B can never itself delegate to a C.

        One-delegate-per-turn: ``live.delegated_this_turn`` is set the
        moment a request with a resolved target clears the exchange and
        per-turn guards (regardless of whether the RBAC/budget checks that
        follow allow or deny it) and is reset only
        when the delegating session's next turn starts EXECUTING — not when a
        message is merely delivered behind the running turn
        (``LiveSession.delegated_this_turn``).

        Returns a JSON-serializable result dict — ``{"status": "ok"|
        "denied"|"degraded", "reason": str | None, "agent_slug": str,
        "answer": str | None, "message": str | None}``. Never raises for an
        expected denial/degrade path (RBAC denial, budget exhaustion, the
        per-user concurrency cap, a delegate that never answered in time):
        a delegation the caller cannot run, or that B could not complete,
        degrades the RESULT — it must never crash A's turn.
        """
        live = self._live.get(chat_id)
        if live is None:
            return {
                "status": "denied",
                "reason": "session_not_live",
                "agent_slug": target_slug,
                "answer": None,
                "message": "The delegating session is no longer live.",
            }

        if _artifact_bound(live) or is_artifact_profile(getattr(live, "profile", None)):
            # B2: a delegated child runs the TARGET agent's owner-derived
            # authority, budget and memories (see the docstring) — an
            # identity escape from a conversation that must stay the
            # reader's own. Refused server-side, before any target lookup.
            write_audit(
                user_email=caller_email,
                action="chat.delegation_denied",
                details={"session_id": chat_id, "target_slug": target_slug, "reason": "companion_session"},
            )
            return {
                "status": "denied",
                "reason": "companion_session",
                "agent_slug": target_slug,
                "answer": None,
                "message": "Delegation is not available from a conversation bound to an artifact.",
            }
        if live.delegation_depth >= _MAX_DELEGATION_DEPTH:
            return {
                "status": "denied",
                "reason": "depth_exceeded",
                "agent_slug": target_slug,
                "answer": None,
                "message": "Delegation is depth-1 only — an agent you were delegated to cannot itself delegate.",
            }
        target, candidates = await asyncio.to_thread(
            _resolve_delegation_target, chat_id, caller_user_id, target_slug, live.agent_id
        )
        if target is None:
            write_audit(
                user_email=caller_email,
                action="chat.delegation_denied",
                details={"session_id": chat_id, "target_slug": target_slug, "reason": "agent_not_runnable"},
            )
            return {
                "status": "denied",
                "reason": "agent_not_runnable",
                "agent_slug": target_slug,
                "answer": None,
                "candidates": candidates,
                "message": (
                    f"No single agent you can use matches '{target_slug}'. "
                    + (
                        "Delegate again with the `id` of one of `candidates`, or ask the person which one they "
                        "meant; this attempt did not use up the turn's delegation."
                        if candidates
                        else "There is no other agent you can use, so tell the person and continue without it."
                    )
                ),
            }
        target_slug = str(target.get("slug") or target_slug)
        consult = await asyncio.to_thread(_exchange_consult_verdict, chat_id, str(target["id"]), caller_user_id)
        if consult is not None and consult != "ok":
            return {
                "status": "denied",
                "reason": consult,
                "agent_slug": target_slug,
                "answer": None,
                "message": (
                    "Your owner does not let you consult this agent while you prepare an answer for another "
                    "person's agent."
                ),
            }
        if live.delegated_this_turn and consult is None:
            return {
                "status": "denied",
                "reason": "already_delegated_this_turn",
                "agent_slug": target_slug,
                "answer": None,
                "message": "Only one delegation is allowed per turn.",
            }
        if is_blank_message(message):
            return {
                "status": "denied",
                "reason": "message_empty",
                "agent_slug": target_slug,
                "answer": None,
                "message": "Type a message to send.",
            }
        live.delegated_this_turn = True

        try:
            child_private = await asyncio.to_thread(
                session_audience.delegation_child_private,
                chat_id,
                caller_user_id=caller_user_id,
                caller_email=caller_email,
                target_owner_id=target.get("owner_user_id"),
            )
        except SourceAccessRefusal:
            return self._private_delegation_denied(chat_id, target_slug, caller_email)

        from app.auth.run_identity import AGENT_PAUSED, agent_run_block

        block = agent_run_block(target, caller_user_id)
        if block:
            write_audit(
                user_email=caller_email,
                action="chat.delegation_denied",
                details={"session_id": chat_id, "target_slug": target_slug, "reason": block},
            )
            reason_text = "it has been paused" if block == AGENT_PAUSED else "its owner's account is deactivated"
            return {
                "status": "denied",
                "reason": block,
                "agent_slug": target_slug,
                "answer": None,
                "message": f"Agent '{target_slug}' is paused: {reason_text}.",
            }

        from app.api.broker_agent_policy import check_budget

        year_month = datetime.now(UTC).strftime("%Y-%m")
        month_total = llm_usage_repo().usage_breakdown_for_month(target["id"], year_month)["total_tokens"]
        if check_budget(target, month_total) == "budget_exhausted":
            write_audit(
                user_email=caller_email,
                action="chat.delegation_denied",
                details={"session_id": chat_id, "target_slug": target_slug, "reason": "budget_exhausted"},
            )
            return {
                "status": "degraded",
                "reason": "budget_exhausted",
                "agent_slug": target_slug,
                "answer": None,
                "message": f"Agent '{target_slug}' has exhausted its monthly token budget; continuing without it.",
            }

        from app.chat import tool_runtime

        in_process = await asyncio.to_thread(tool_runtime.in_process_agent, target["id"])
        try:
            # The child's depth is written on its row at creation, before it
            # is ever attached, so every later rebuild of it — this process
            # or another, after a restart or a takeover — reads it back.
            if in_process is not None:
                child = await asyncio.to_thread(
                    tool_runtime.open_session,
                    user_email=caller_email,
                    agent=in_process,
                    origin=await asyncio.to_thread(inherited_origin, chat_id),
                    delegation_depth=live.delegation_depth + 1,
                    delegated_from=chat_id,
                    private=child_private,
                )
            else:
                child = await self.create_session(
                    user_email=caller_email,
                    surface=Surface.API,
                    agent_id=target["id"],
                    delegation_depth=live.delegation_depth + 1,
                    origin=await asyncio.to_thread(inherited_origin, chat_id),
                    delegated_from=chat_id,
                    private=child_private,
                )
        except ConcurrencyCapHit:
            return {
                "status": "degraded",
                "reason": "concurrency_cap",
                "agent_slug": target_slug,
                "answer": None,
                "message": f"Agent '{target_slug}' could not be started right now (too many active sessions).",
            }

        failure: dict | None = None
        if in_process is not None:
            try:
                delegated = await tool_runtime.run_one_shot(
                    user_email=caller_email,
                    agent=in_process,
                    prompt=message,
                    timeout_s=_DELEGATION_TIMEOUT_S,
                    session=child,
                )
            except ConcurrencyCapHit:
                return {
                    "status": "degraded",
                    "reason": "concurrency_cap",
                    "agent_slug": target_slug,
                    "answer": None,
                    "message": f"Agent '{target_slug}' could not be started right now (too many active sessions).",
                }
            answer, timed_out, failure = delegated["answer"], delegated["timed_out"], delegated["error"]
        else:
            from app.chat.headless import HeadlessSink, _wait_for_sink

            sink = HeadlessSink()
            await self.attach(child.id, sink, is_primary=True)
            await self.send_user_message(child.id, message, sender_email=caller_email)
            timed_out = await _wait_for_sink(
                self,
                child.id,
                sink,
                _DELEGATION_TIMEOUT_S,
                agent_id=target["id"],
                owner_user_id=caller_user_id,
            )
            answer = sink.answer

        try:
            await turn_record.fold_child(_executing_turn_id(live), child.id)
        except TurnMarksUnavailable:
            return {
                "status": "degraded",
                "reason": "sp_marks_unavailable",
                "agent_slug": target_slug,
                "answer": None,
                "child_session_id": child.id,
                "message": f"Agent '{target_slug}' answered, but its sources could not be recorded; continuing without it.",
            }
        if answer and not await asyncio.to_thread(session_audience.delegated_answer_may_return, chat_id, child.id):
            write_audit(
                user_email=caller_email,
                action="chat.delegation_denied",
                details={
                    "session_id": chat_id,
                    "child_session_id": child.id,
                    "target_slug": target_slug,
                    "reason": "session_not_private",
                },
            )
            return {
                "status": "denied",
                "reason": "session_not_private",
                "agent_slug": target_slug,
                "answer": None,
                "child_session_id": child.id,
                "message": SourceAccessRefusal("session_not_private").to_detail()["hint"],
            }
        write_audit(
            user_email=caller_email,
            action="chat.delegation",
            details={
                "session_id": chat_id,
                "child_session_id": child.id,
                "target_agent_id": target["id"],
                "target_slug": target_slug,
                "timed_out": timed_out,
            },
        )
        if timed_out and not answer:
            return {
                "status": "degraded",
                "reason": "timeout",
                "agent_slug": target_slug,
                "answer": None,
                "child_session_id": child.id,
                "message": f"Agent '{target_slug}' did not answer in time.",
            }
        if failure is not None and not answer:
            return {
                "status": "degraded",
                "reason": str(failure.get("kind") or "turn_failed"),
                "agent_slug": target_slug,
                "answer": None,
                "child_session_id": child.id,
                "message": f"Agent '{target_slug}' could not finish: {failure.get('message')}",
            }
        return {
            "status": "ok",
            "reason": None,
            "agent_slug": target_slug,
            "answer": answer,
            "child_session_id": child.id,
            "message": None,
        }

    async def _ensure_slack_sink(self, live: LiveSession, slack_origin: dict) -> object | None:
        """Make sure ``live`` has a ``SlackSinkBridge`` for the Slack
        channel in ``slack_origin`` (``{"channel": ..., "thread_ts": ...}``),
        creating and seating one if missing.

        Needed on the OWNER when processing a user message forwarded from a
        Slack webhook that landed on a different replica: a cross-gateway
        takeover builds its LiveSession with ``sinks=[]``, and the
        non-owning webhook handler deliberately never attaches a sink
        (services.slack_bot.events), so without this the runner's replies
        for a Slack-surfaced session silently stop reaching Slack.

        ``web_base`` comes from :func:`app.instance_config.get_public_url` —
        the same resolution (``PUBLIC_URL`` env > ``server.public_url`` in
        instance.yaml) the ordinary Slack DM/mention path uses via
        ``app.state.public_url``. This path used to read ``SERVER_URL``
        directly, so a deployment configuring only ``server.public_url`` got a
        Continue-on-web button everywhere EXCEPT here (Devin Review on #1157);
        ``SERVER_URL`` stays as a fallback so deployments setting only it keep
        working. Unset still degrades to no button, matching
        SlackSinkBridge's own empty-``web_base`` behavior. Import
        is lazy + guarded so a deployment without the Slack extras
        installed degrades to a logged skip, never a crash in the consumer
        loop. Best-effort by design: idempotent per (session, channel).

        Returns the ``SlackSinkBridge`` this call just built and seated, or
        ``None`` when one already covered ``channel`` (nothing to do) or
        seating failed. The caller (``_inbound_consumer_loop``) needs that
        reference for exactly one thing: this method withholds a pending
        ``confirmation_required`` replay from a freshly built bridge on the
        assumption that the forwarded message about to be delivered will
        resolve the stall (review on #2460) — if that delivery then
        FAILS, the assumption breaks, and the caller must replay the stall
        to this specific bridge itself rather than leave it never told at
        all (review on #2460, round 2).
        """
        from app.instance_config import get_public_url

        channel = (slack_origin or {}).get("channel") or ""
        if not channel:
            return None
        try:
            from services.slack_bot.sink import SlackSinkBridge
        except Exception:
            logger.warning("cannot import SlackSinkBridge — Slack reply sink not re-established for %s", live.chat_id)
            return None

        def covered() -> bool:
            return any(isinstance(e.sink, SlackSinkBridge) and e.sink._channel == channel for e in live.sinks)

        if covered():
            return None
        public_url = await asyncio.to_thread(get_public_url)
        if covered():
            return None
        sink = SlackSinkBridge(
            channel=channel,
            thread_ts=(slack_origin or {}).get("thread_ts") or "",
            chat_id=live.chat_id,
            owner=live.user_email,
            web_base=(public_url or os.environ.get("SERVER_URL", "").rstrip("/")),
            is_dm=(live.surface == Surface.SLACK_DM.value),
        )
        live.sinks.append(SinkEntry(participant_email=live.user_email, sink=sink))
        logger.info("re-established Slack sink for %s (channel %s) on forwarded message", live.chat_id, channel)
        # This path appends straight into live.sinks rather than going through
        # _seat_sink/add_sink, so the replay has to be explicit here. Awaited,
        # not fired off: a bare create_task has no strong reference and a GC
        # cycle can collect it mid-flight — the same latent bug already fixed
        # once in this runner's stdin reader.
        #
        # include_confirmation=False (review on #2460): this method's
        # only caller (`_inbound_consumer_loop`) delivers the forwarded
        # message to THIS SAME `live` immediately after it returns — the
        # very message that resolves a pending tool-call-budget stall. A
        # confirmation_required replay here would nudge "continue" right as
        # that continuation lands. Approval/question cards carry no such
        # guarantee (their own reply doesn't resolve the gate that raised
        # them), so they still replay unconditionally.
        await self._replay_pending_approvals_to(live, sink, include_confirmation=False)
        return sink

    async def _ensure_reply_origin_sink(self, live: LiveSession, reply_origin: dict) -> object | None:
        from app.chat.reply_origins import build_sink, origin_kind

        if origin_kind(reply_origin) is None:
            logger.warning("inbound consumer: reply origin of an unknown kind ignored for %s", live.chat_id)
            return None
        for entry in live.sinks:
            existing = getattr(entry.sink, "reply_origin", None)
            if existing is not None and existing == reply_origin:
                return None
        sink = build_sink(reply_origin, chat_id=live.chat_id, owner_email=live.user_email)
        if sink is None:
            return None
        live.sinks.append(SinkEntry(participant_email=live.user_email, sink=sink))
        stale = [
            entry.sink
            for entry in live.sinks
            if origin_kind(getattr(entry.sink, "reply_origin", None)) == reply_origin["kind"]
            and getattr(entry.sink, "reply_origin", None) != reply_origin
        ]
        for old in stale:
            await self.detach_sink(live.chat_id, old)
            with contextlib.suppress(Exception):
                await old.close()
        logger.info("re-established %s reply sink for %s on forwarded message", reply_origin["kind"], live.chat_id)
        await self._replay_pending_approvals_to(live, sink, include_confirmation=False)
        return sink

    async def _forward_inbound_message(
        self,
        chat_id: str,
        text: str,
        *,
        sender_email: str | None,
        slack_origin: dict | None = None,
        client_msg_id: str | None = None,
        response_format: dict | None = None,
        reply_origin: dict | None = None,
    ) -> None:
        """Hand a user message to whichever gateway actually owns
        ``chat_id`` (wave-2F task 4) instead of delivering it locally.

        Called by send_user_message when THIS gateway has no local
        ``LiveSession`` for ``chat_id`` and ``app.chat.routing.owner_of``
        says a DIFFERENT gateway does — spawning/resuming a second runner
        here would be wrong (duplicate sandbox, split conversation
        history). Runs the exact same sender-keyed budget/rate-limit gate
        and chat_messages persistence the direct-owner path does (so limits
        and history are identical no matter which gateway physically
        receives the request), then publishes the raw text to
        ``app.chat.inbound``'s ``chat-in:{chat_id}`` stream instead of
        writing to a local stdin — the owner's ``_inbound_consumer_loop``
        picks it up in seq order.

        Raises ``SessionNotFound`` if the session row itself is gone (the
        lease said someone owns it, but the repo disagrees — treat the
        same as the direct path's "no such session"), or
        ``app.chat.inbound.InboundPublishFailed`` if the coordination
        backend rejects the publish (surfaced to the caller as a clean,
        specific, catchable error — see that module's docstring for why
        this one is not swallowed like most coordination helpers here).

        Implementation lives module-level (``produce_inbound_user_message``)
        so an api-role process with NO ChatManager can run the identical
        thin-producer path (wave-2F final review F1).
        """
        return await produce_inbound_user_message(
            self._repo,
            self._config,
            chat_id,
            text,
            sender_email=sender_email,
            slack_origin=slack_origin,
            client_msg_id=client_msg_id,
            reply_origin=reply_origin,
            **({"response_format": response_format} if response_format is not None else {}),
        )

    async def _ensure_forwarded_reply_sink(self, live: LiveSession, entry: dict):
        slack_origin = entry.get("slack")
        if slack_origin:
            return await self._ensure_slack_sink(live, slack_origin)
        reply_origin = entry.get("reply_origin")
        if reply_origin:
            return await self._ensure_reply_origin_sink(live, reply_origin)
        return None

    async def _inbound_consumer_loop(self, live: LiveSession) -> None:
        """Feed ``chat-in:{chat_id}`` stream entries into this (owning)
        gateway's local runner stdin, in seq order, deduped by inbound seq
        (wave-2F task 4).

        Runs for the LiveSession object's entire lifetime — started once in
        _spawn_live/_resume_from_row, cancelled only in kill() (see
        LiveSession.inbound_task's docstring for why it is NOT tied to
        pause/respawn like the pump/wait tasks): a message can legitimately
        arrive via another gateway's ``publish_inbound`` while this session
        is PAUSED, and this loop must still notice it and resume the
        session, mirroring what send_user_message's direct-call owner path
        already does.

        Wakes on the ``chat-in-notify:{chat_id}`` pub/sub channel for
        prompt delivery, with a bounded poll (``_INBOUND_POLL_INTERVAL_SEC``)
        as the fallback for a missed/undelivered notify — see
        ``app.chat.inbound``'s module docstring. The notify handler may run
        on a different OS thread than this task's event loop (the redis
        backend's pub/sub listener thread — see
        ``RedisCoordinationBackend._listen_loop``), so it only ever calls
        ``loop.call_soon_threadsafe`` to marshal the wake-up, never touches
        asyncio state directly.
        """
        chat_id = live.chat_id
        loop = asyncio.get_running_loop()
        wake = asyncio.Event()

        def _on_notify(_message: str) -> None:
            try:
                loop.call_soon_threadsafe(wake.set)
            except RuntimeError:
                # Loop already closed (session torn down mid-notify) — the
                # unsubscribe in the finally below will stop future calls;
                # this one just has nothing left to wake.
                pass

        # Seed the dedup cursor from the CURRENT chat-in-seq counter before
        # the first read (wave-2F final review F3). A brand-new LiveSession
        # starts at inbound_last_seq=0, but the chat-in:{chat_id} stream
        # RETAINS up to STREAM_MAXLEN already-delivered entries — a
        # takeover (or any fresh consumer start for a session with history)
        # that read from 0 would re-feed every retained user message to the
        # fresh runner (duplicate LLM answers for turns the user already
        # got) and RE-EXECUTE retained control entries (a stale kill would
        # tear the just-taken-over session right back down). Accepted
        # trade-off, deliberately documented: an entry published before
        # this peek but never delivered by the previous owner (the narrow
        # published-but-undelivered window around an ownership change) is
        # skipped too — at-most-once across a takeover, in exchange for
        # never replaying the retained stream. In-process respawns never
        # re-enter here (this task survives pause/resume — see
        # LiveSession.inbound_task), so a warm cursor is never clobbered.
        if live.inbound_last_seq == 0:
            live.inbound_last_seq = await asyncio.to_thread(inbound.peek_seq, chat_id)
        unsubscribe = inbound.subscribe_notify(chat_id, _on_notify)
        try:
            while True:
                entries = await asyncio.to_thread(inbound.read_new, chat_id, live.inbound_last_seq)
                for entry in entries:
                    seq = entry.get("seq")
                    if not isinstance(seq, int) or seq <= live.inbound_last_seq:
                        continue  # already consumed, or a malformed entry — dedup guard
                    # Typed envelope (multi-replica gate lift): entries are
                    # either user messages (default — entries published
                    # before the envelope existed carry no "type" and must
                    # keep flowing to stdin) or CONTROL commands published
                    # by a NON-owning gateway's kill()/cancel() — those are
                    # dispatched to the LOCAL kill/cancel here, never to
                    # the runner's stdin.
                    if entry.get("type") == "pending_turn":
                        live.inbound_last_seq = seq
                        self.schedule_pending_dispatch(chat_id)
                        continue
                    if entry.get("type", "user_message") == "control":
                        live.inbound_last_seq = seq
                        command = entry.get("command")
                        if command == "kill":
                            # The forwarded teardown is ACKNOWLEDGED once it
                            # has actually run (Devin Review on #2529, round
                            # 17): a permanent delete on another replica is
                            # waiting on this answer before it removes the
                            # only row that points at this sandbox, and the
                            # routing lease cannot serve as that answer —
                            # `_kill_locked` releases it BEFORE destroying
                            # the sandbox, on purpose, so a reconnect can be
                            # re-routed promptly.
                            # The requester's own operation id, echoed back
                            # with the result: two lifecycle requests for one
                            # conversation must not read each other's answer
                            # (Devin Review on #2529, round 20).
                            op_id = str(entry.get("op_id") or "")
                            try:
                                await self._remote_kill(chat_id, reason=entry.get("reason") or "remote_kill")
                            except Exception as exc:
                                logger.exception("inbound consumer: remote kill failed for %s", chat_id)
                                inbound.publish_kill_ack(
                                    chat_id, op_id, ok=False, reason=f"{type(exc).__name__}: {exc}"
                                )
                                return
                            inbound.publish_kill_ack(chat_id, op_id, ok=True)
                            # kill() just cancelled this very task (see
                            # LiveSession.inbound_task) — stop consuming
                            # instead of racing the pending cancellation.
                            return
                        if command == "cancel" and entry.get("signal_only") and entry.get("turn_id"):
                            try:
                                await self.signal_turn_cancel(chat_id, str(entry["turn_id"]))
                            except Exception:
                                logger.exception("inbound consumer: remote stop signal failed for %s", chat_id)
                        elif command == "cancel":
                            try:
                                await self.cancel(
                                    chat_id,
                                    expected_turn_id=entry.get("turn_id") or None,
                                    run_id=entry.get("run_id") or None,
                                    running_only=bool(entry.get("running_only")),
                                )
                            except Exception:
                                logger.exception("inbound consumer: remote cancel failed for %s", chat_id)
                        elif command == agent_run_cancel.CONTROL_CANCEL_TEARDOWN:
                            if entry.get("chat_turn") and entry.get("turn_id"):
                                torn_down = await self.stop_turn_teardown(
                                    chat_id, str(entry.get("op_id") or ""), turn_id=str(entry["turn_id"])
                                )
                            else:
                                torn_down = await self.cancel_teardown(
                                    chat_id,
                                    str(entry.get("op_id") or ""),
                                    turn_id=entry.get("turn_id") or None,
                                    run_id=entry.get("run_id") or None,
                                )
                            if torn_down:
                                return
                        elif command == "steer":
                            try:
                                await self.steer(
                                    chat_id,
                                    str(entry.get("turn_id") or ""),
                                    str(entry.get("text") or ""),
                                    sender_email=str(entry.get("sender") or ""),
                                    client_msg_id=str(entry.get("client_msg_id") or ""),
                                    forwarded=True,
                                )
                            except Exception as exc:
                                from app.chat.steering import SteeringRefused

                                await self._broadcast(
                                    live,
                                    {
                                        "type": "steer_result",
                                        "turn_id": entry.get("turn_id"),
                                        "client_msg_id": str(entry.get("client_msg_id") or ""),
                                        "status": "rejected",
                                        "reason": exc.reason if isinstance(exc, SteeringRefused) else "delivery_failed",
                                    },
                                )
                        elif command == "background_update":
                            from sqlalchemy.exc import SQLAlchemyError

                            try:
                                await self.deliver_background_update(
                                    str(entry.get("job_id") or ""), str(entry.get("update_id") or ""), forwarded=True
                                )
                            except (OSError, RuntimeError, ValueError, TypeError, SQLAlchemyError):
                                logger.exception("bound background update could not be delivered for %s", chat_id)
                        elif command == "approval":
                            # Approval decision forwarded from a non-owning
                            # gateway. Deliver straight to the local runner's
                            # stdin; if the session died meanwhile the pending
                            # request died with it — drop with a log, never
                            # re-publish (that would loop).
                            if live.handle is not None:
                                try:
                                    fwd_decision = str(entry.get("decision", "deny"))
                                    await self._answer_forwarded(
                                        chat_id,
                                        "approval",
                                        entry,
                                        _approval_fingerprint(fwd_decision, str(entry.get("change") or ""))
                                        if entry.get("idempotency_key")
                                        else "",
                                        functools.partial(self._consume_forwarded_approval, live, entry, fwd_decision),
                                    )
                                except Exception:
                                    logger.exception("inbound consumer: approval delivery failed for %s", chat_id)
                            else:
                                logger.info("inbound consumer: dropping approval for %s (no live runner)", chat_id)
                        elif command == "admin_change":
                            try:
                                await self._deliver_admin_change(live, str(entry.get("request_id") or ""))
                            except Exception:
                                logger.exception("inbound consumer: admin change delivery failed for %s", chat_id)
                        elif command == "outside_content":
                            try:
                                await self._deliver_outside_content(live)
                            except Exception:
                                logger.exception("inbound consumer: outside content delivery failed for %s", chat_id)
                        elif command == "question":
                            # Question answer forwarded from a non-owning
                            # gateway — same posture as "approval" above. The
                            # publisher already hardened the answers dict;
                            # _deliver_local_question re-derives dismissed
                            # from an empty/missing one.
                            if live.handle is not None:
                                try:
                                    entry_answers = entry.get("answers")
                                    fwd_dismissed = bool(entry.get("dismissed"))
                                    await self._answer_forwarded(
                                        chat_id,
                                        "question",
                                        entry,
                                        _question_fingerprint(
                                            entry_answers if isinstance(entry_answers, dict) else None, fwd_dismissed
                                        )
                                        if entry.get("idempotency_key")
                                        else "",
                                        functools.partial(self._consume_forwarded_question, live, entry, fwd_dismissed),
                                    )
                                except Exception:
                                    logger.exception("inbound consumer: question delivery failed for %s", chat_id)
                            else:
                                logger.info(
                                    "inbound consumer: dropping question answer for %s (no live runner)", chat_id
                                )
                        else:
                            logger.warning(
                                "inbound consumer: unknown control command %r for %s (seq %s) — skipped",
                                command,
                                chat_id,
                                seq,
                            )
                        continue
                    text = entry.get("text", "")
                    if live.state == SessionState.DEAD:
                        # Nothing left to deliver to — advance past it anyway
                        # so a dead session's consumer doesn't spin
                        # re-fetching the same entries every tick until
                        # kill() cancels it.
                        live.inbound_last_seq = seq
                        continue
                    if await self._forwarded_turn_refused(chat_id, entry.get("turn_id")):
                        live.inbound_last_seq = seq
                        continue
                    if live.state == SessionState.PAUSED:
                        if self._shutting_down:
                            # The drain has parked this session; waking it to
                            # deliver would hand it a sandbox nothing is left
                            # to tear down. The message stays in the stream
                            # (the cursor is not advanced) for the successor.
                            return
                        try:
                            await self._refuse_if_computers_off(chat_id, live)
                            await self._resume_live(live)
                        except SessionRuntimeUnavailable as exc:
                            await self._ensure_forwarded_reply_sink(live, entry)
                            await self._broadcast(live, _forwarded_refusal_frame(exc, entry))
                            live.inbound_last_seq = seq
                            continue
                    if live.handle is None:
                        live.inbound_last_seq = seq
                        continue
                    slack_origin = entry.get("slack")
                    rebuilt_slack_sink = None
                    if slack_origin:
                        # The message entered via a Slack webhook on a
                        # NON-owning replica — make sure the runner's reply
                        # has somewhere to land on Slack (a takeover builds
                        # LiveSession with sinks=[], and the non-owning
                        # webhook handler never attaches one).
                        rebuilt_slack_sink = await self._ensure_slack_sink(live, slack_origin)
                    reply_origin = entry.get("reply_origin")
                    if reply_origin and not slack_origin:
                        rebuilt_slack_sink = await self._ensure_reply_origin_sink(live, reply_origin)
                    try:
                        # entry["turn_id"] (present since
                        # produce_inbound_user_message started minting it
                        # before persisting the user row) is threaded
                        # through so this turn agrees with the persisted
                        # row; entry["message_id"] (that same row's own id,
                        # #2365 review) is threaded the same way so memory
                        # provenance can record source_message_id for a
                        # forwarded turn too. An entry from an older replica
                        # carries neither, and _deliver_local_user_message
                        # mints a fresh turn id exactly as it always has.
                        await self._deliver_local_user_message(
                            live,
                            text,
                            turn_id=entry.get("turn_id"),
                            message_id=entry.get("message_id"),
                            # entry["sender"] joined the envelope for the
                            # same reason the two above did; an entry from a
                            # replica that predates it carries no sender and
                            # the turn is treated as unattributed rather
                            # than attributed to the owner.
                            sender_email=entry.get("sender"),
                            **(
                                {"response_format": entry["response_format"]}
                                if entry.get("response_format") is not None
                                else {}
                            ),
                        )
                    except SessionRuntimeUnavailable as exc:
                        await self._broadcast(live, _forwarded_refusal_frame(exc, entry))
                    except Exception:
                        logger.exception("inbound consumer: delivery failed for %s seq %s; skipping", chat_id, seq)
                        # _ensure_slack_sink withheld a pending
                        # confirmation_required replay from a freshly built
                        # bridge above, betting that THIS delivery would
                        # resolve the stall (review on #2460). It just
                        # failed instead — _deliver_local_user_message's own
                        # failure path never clears pending_confirmation, so
                        # the stall is still real, and this bridge — seated
                        # only moments ago — never heard about it at all.
                        # Replay it now rather than leave the thread silent
                        # (review on #2460, round 2).
                        #
                        # The READ is taken under `live._stdin_lock` — the
                        # same lock `_deliver_local_user_message` clears
                        # `pending_confirmation` under — so it can never
                        # observe a half-resolved state. The SEND runs
                        # outside the lock (review on #2460, round 4):
                        # round 3 held the lock across this network call too,
                        # but `send_json` is an external Slack HTTP request,
                        # and `_stdin_lock` also serializes every OTHER
                        # write to this session's runner (a legitimate
                        # "continue" or "cancel" arriving on any path) —
                        # blocking those for the length of a Slack round trip
                        # to prevent one rare, low-harm stale nudge trades a
                        # real availability regression for a cosmetic one.
                        # The narrow race this reopens (a message resolves
                        # the stall in the gap between the read below and
                        # `send_json` actually landing) is accepted: at
                        # worst it posts one redundant "continue" reminder,
                        # never a missed one and never a blocked runner.
                        async with live._stdin_lock:
                            frame_to_notify = live.pending_confirmation
                        if rebuilt_slack_sink is not None and frame_to_notify is not None:
                            with contextlib.suppress(Exception):
                                await rebuilt_slack_sink.send_json(
                                    {**frame_to_notify, "attended": _approval_attended(live)}
                                )
                    live.inbound_last_seq = seq
                wake.clear()
                try:
                    await asyncio.wait_for(wake.wait(), timeout=_INBOUND_POLL_INTERVAL_SEC)
                except TimeoutError:
                    pass
        except asyncio.CancelledError:
            raise
        finally:
            if unsubscribe is not None:
                try:
                    unsubscribe()
                except Exception:
                    logger.debug("inbound consumer unsubscribe failed for %s", chat_id, exc_info=True)

    def early_admission_available(self) -> bool:
        self._refuse_if_shutting_down("save a message")
        return early_admission.enabled(self._config)

    async def admit_user_message(
        self,
        chat_id: str,
        text: str,
        *,
        sender_email: str,
        client_msg_id: str,
        request_digest: str,
        dispatch_options: dict[str, Any],
    ) -> Any:
        self._refuse_if_shutting_down("save a message")
        early_admission.mark_admission("cap_read_begin")
        active, awaiting = await asyncio.to_thread(self.cap_session_ids, sender_email)
        early_admission.mark_admission("cap_read_done")
        return await early_admission.admit_user_message(
            self._repo,
            self._config,
            chat_id,
            text,
            sender_email=sender_email,
            client_msg_id=client_msg_id,
            request_digest=request_digest,
            dispatch_options=dispatch_options,
            other_active_chat_ids=tuple(sorted(active)),
            awaiting_answer_chat_ids=tuple(sorted(awaiting)),
        )

    async def publish_admitted_turn_state(self, chat_id: str, turn_id: str) -> None:
        try:
            if not use_pg():
                return
            row = await asyncio.to_thread(chat_turns_repo().get_turn, chat_id, turn_id)
            if row is None or row.get("admission_payload") is None:
                return
            frame = {"type": "turn_state", "turn_id": turn_id, "exec_state": row["exec_state"]}
            if row.get("outcome"):
                frame["outcome"] = row["outcome"]
            if row.get("evidence"):
                frame["evidence"] = row["evidence"]
            if row.get("stop_confirmed_at") is not None:
                frame["stop"] = "confirmed"
            live = self._live.get(chat_id)
            if live is not None:
                await self._broadcast(live, frame)
            else:
                stamp_frame(chat_id, frame)
                await append_frame(chat_id, frame)
        except Exception:
            logger.warning("Admitted turn state publication unavailable for %s", chat_id, exc_info=True)

    def _start_pending_dispatcher(self) -> None:
        if self._shutting_down or not use_pg():
            return
        if self._pending_dispatch_poll is None or self._pending_dispatch_poll.done():
            self._pending_dispatch_poll = asyncio.create_task(self._pending_dispatch_loop())

    def schedule_pending_dispatch(self, chat_id: str) -> None:
        if self._shutting_down or not use_pg():
            return
        self._start_pending_dispatcher()
        if chat_id in self._pending_dispatch_tasks or len(self._pending_dispatch_tasks) >= 8:
            self._pending_dispatch_wake.set()
            return
        task = asyncio.create_task(self._dispatch_pending_chat(chat_id))
        self._pending_dispatch_tasks[chat_id] = task

        def finished(done: asyncio.Task) -> None:
            if self._pending_dispatch_tasks.get(chat_id) is done:
                self._pending_dispatch_tasks.pop(chat_id, None)
            if not done.cancelled() and done.exception() is not None:
                logger.warning("Pending chat dispatch failed for %s", chat_id, exc_info=done.exception())
            if self._pending_scan_backlog or self._pending_scan_cursor is not None:
                self._pending_dispatch_wake.set()

        task.add_done_callback(finished)

    async def _pending_dispatch_loop(self) -> None:
        while not self._shutting_down:
            self._pending_dispatch_wake.clear()
            try:
                if len(self._pending_dispatch_tasks) < 8:
                    if not self._pending_scan_backlog:
                        if self._pending_scan_before is None:
                            self._pending_scan_before = datetime.now(UTC)
                        page = await asyncio.to_thread(
                            chat_turns_repo().list_pending_chats,
                            100,
                            after=self._pending_scan_cursor,
                            before=self._pending_scan_before,
                        )
                        self._pending_scan_cursor = page.cursor
                        self._pending_scan_backlog.extend(page.chat_ids)
                        if page.cursor is None:
                            self._pending_scan_before = None
                            if not page.chat_ids and not early_admission.enabled(self._config):
                                return
                    while self._pending_scan_backlog and len(self._pending_dispatch_tasks) < 8:
                        chat_id = self._pending_scan_backlog.popleft()
                        if chat_id not in self._pending_dispatch_tasks:
                            self.schedule_pending_dispatch(chat_id)
            except Exception:
                logger.warning("Pending chat dispatch scan unavailable", exc_info=True)
            try:
                await asyncio.wait_for(self._pending_dispatch_wake.wait(), timeout=_INBOUND_POLL_INTERVAL_SEC)
            except TimeoutError:
                pass

    async def _pending_refusal_reason(self, chat_id: str, row: dict[str, Any]) -> str | None:
        envelope = row["admission_payload"]
        if not early_admission.enabled(self._config):
            return "admission_disabled"
        if datetime.fromisoformat(envelope["start_deadline_at"]) <= datetime.now(UTC):
            return "runner_not_ready"
        if not row.get("user_message_id") or not await asyncio.to_thread(
            self._repo.has_message, chat_id, row["user_message_id"], sender_email=row["user_email"]
        ):
            return "message_missing"
        return await early_admission.pending_refusal_reason(
            self._repo,
            self._config,
            chat_id,
            sender_email=row["user_email"],
            actor_user_id=envelope["actor_user_id"],
            dispatch_options=envelope["dispatch"],
        )

    async def _settle_pending_refusal(self, chat_id: str, row: dict[str, Any], reason: str) -> None:
        applied = await asyncio.to_thread(
            chat_turns_repo().settle_pending,
            chat_id,
            row["turn_id"],
            actor_user_id=row["admission_payload"]["actor_user_id"],
            reason=reason,
        )
        if applied:
            await self.publish_admitted_turn_state(chat_id, row["turn_id"])

    async def _dispatch_pending_chat(self, chat_id: str) -> None:
        pending_origin = time.monotonic_ns()
        repo = chat_turns_repo()
        rows = await asyncio.to_thread(repo.list_pending_turns, chat_id)
        timing_rows_read = time.monotonic_ns()
        if not rows or self._shutting_down:
            return
        owner = await asyncio.to_thread(repo.get_owner, chat_id)
        timing_owner_read = time.monotonic_ns()
        if owner is not None and owner.get("lease_live") and owner["owner_gateway"] != routing.this_gateway_id():
            with contextlib.suppress(inbound.InboundPublishFailed):
                await inbound.publish_pending_wake(chat_id)
            return
        for row in rows:
            if self._shutting_down:
                return
            timing_origin = time.monotonic_ns()
            timing_points = [("pending_turn_enter", timing_origin)]

            def mark_dispatch(stage: str, points: list[tuple[str, int]] = timing_points) -> None:
                if len(points) < 32:
                    points.append((stage, time.monotonic_ns()))

            reason = await self._pending_refusal_reason(chat_id, row)
            mark_dispatch("pending_authority_complete")
            if reason is not None:
                await self._settle_pending_refusal(chat_id, row, reason)
                continue
            deadline = datetime.fromisoformat(row["admission_payload"]["start_deadline_at"])
            before_live = self._live.get(chat_id)
            was_paused = before_live is not None and before_live.state == SessionState.PAUSED
            try:
                try:
                    async with asyncio.timeout(max((deadline - datetime.now(UTC)).total_seconds(), 0.0)):
                        mark_dispatch("session_lock_wait")
                        async with self._get_session_lock(chat_id):
                            mark_dispatch("session_lock_acquired")
                            live = await self._ensure_live_locked(chat_id)
                            mark_dispatch("ensure_live_complete")
                except TimeoutError as exc:
                    self._note_chat_start_failure(chat_id, exc)
                    raise
                if live.expected_runner_protocol == 4:
                    with contextlib.suppress(Exception):
                        logger.info(
                            "chat_timing_v1 %s",
                            json.dumps(
                                {
                                    "kind": "copilot_pending_dispatch",
                                    "chat_id": chat_id,
                                    "turn_id": row["turn_id"],
                                    "origin_ns": timing_origin,
                                    "pending_rows_read_ms": round((timing_rows_read - pending_origin) / 1_000_000, 3),
                                    "owner_read_ms": round((timing_owner_read - timing_rows_read) / 1_000_000, 3),
                                    "had_live": int(before_live is not None),
                                    "was_paused": int(was_paused),
                                    "points_ms": [
                                        (stage, round((at - timing_origin) / 1_000_000, 3))
                                        for stage, at in timing_points
                                    ],
                                },
                                separators=(",", ":"),
                            ),
                        )
                await self._deliver_local_user_message(
                    live,
                    "",
                    turn_id=row["turn_id"],
                    pending_admission=row,
                    sender_email=row["user_email"],
                    response_format=row["admission_payload"]["dispatch"].get("response_format"),
                )
            except TurnAlreadySettled:
                continue
            except (ChatOwnedElsewhere, ChatTurnQuiescing, ChatShuttingDown):
                return
            except TimeoutError:
                await self._settle_pending_refusal(chat_id, row, "runner_not_ready")
            except SessionPluginsChanged as exc:
                await self._settle_pending_refusal(chat_id, row, exc.code)
                refused_live = self._live.get(chat_id)
                if refused_live is not None:
                    await self._broadcast(
                        refused_live,
                        {
                            "type": "error",
                            "kind": exc.code,
                            "message": str(exc),
                            **session_refusal_detail(exc),
                            "turn_id": row["turn_id"],
                            "persisted": True,
                        },
                    )
            except ComputerStartFailed:
                await self._settle_pending_refusal(chat_id, row, "computer_start_failed")
            except CompanionTurnRefused:
                await self._settle_pending_refusal(chat_id, row, "companion_access_revoked")
            except Exception:
                logger.warning("Pending runner startup/delivery unavailable for %s", chat_id, exc_info=True)
                return

    async def send_user_message(
        self,
        chat_id: str,
        text: str,
        *,
        sender_email: str | None = None,
        slack_origin: dict | None = None,
        client_msg_id: str | None = None,
        turn_id: str | None = None,
        response_format: dict | None = None,
        reply_origin: dict | None = None,
    ) -> None:
        """Deliver ``text`` to ``chat_id``'s runner, forwarding to the owning
        gateway if this process doesn't host the session (wave-2F task 4).

        Returns the persisted user row's id — from the local persist or the
        forwarded producer alike — or ``None`` when this call persisted
        nothing (a duplicate ``client_msg_id`` dropped by the claim). A
        failure AFTER the row exists raises
        :class:`UserMessagePersistedButUndelivered` on both paths.

        ``client_msg_id`` (#1973) makes one submit idempotent at this single
        ingress: whoever wins the ATOMIC claim immediately before the persist
        (``claim_user_message`` — a set-if-absent in the coordination backend,
        so it holds across coroutines AND across replicas) writes the row; a
        later call carrying an already-claimed id is dropped whole — no second
        ``chat_messages`` row, no second turn. The reported symptom was a
        session holding the same question twice with no answer at all, and
        this closes it for every re-delivery of one submit regardless of which
        path re-delivered it: the web WS route's wait-for-runner retry, a
        client that re-sends after a dropped socket, a double submit, or a
        forward to the owning gateway (the id rides that path too, and the
        thin producer claims through the same helper). A claim is taken only
        at the persist, never before, so a method that raises on the way there
        (``SessionNotFound`` while the sandbox is still booting) leaves the
        retry that exists for exactly that case working. ``_accepted_msg_ids``
        is a process-local fast path in front of it, not the guard itself.

        ``slack_origin`` (``{"channel": ..., "thread_ts": ...}``) marks a
        message that entered via a Slack webhook on a replica that does NOT
        own the session: it rides the forwarded envelope so the OWNER's
        inbound consumer can (re-)establish a ``SlackSinkBridge`` before
        delivering (see ``_ensure_slack_sink``). Callers on the owning
        replica don't pass it — the webhook handler there seats the sink
        itself.

        Ordering disclosure: direct-owner delivery (this method's local path,
        via ``_deliver_local_user_message``) and stream-forwarded delivery
        (``_inbound_consumer_loop``, fed by ``_forward_inbound_message`` on
        other gateways) share no total order across each other. Only
        forwarded messages flow through the ``chat-in:{chat_id}`` seq
        stream; a message delivered locally on this gateway and one
        forwarded from another gateway race on ``live._stdin_lock`` with no
        defined relative order — whichever acquires it first is written to
        the runner's stdin first, regardless of send time. Each of the two
        paths is internally ordered (local sends serialize amongst
        themselves; forwarded sends are delivered in stream seq order by
        the single owning ``_inbound_consumer_loop``), just not against each
        other. This is a narrow, accepted gap under the current sticky-WS
        topology: a web client's WS is sticky to the owning gateway (so web
        traffic is always local), and Slack is the only surface that
        realistically forwards cross-gateway today. A cheap global order
        would need every local send to also round-trip through the shared
        stream, which is not worth it for this edge case — revisit if a
        second surface starts forwarding regularly.

        Double-spawn fix: the "no local live session yet" branch below used
        to run its own spawn/resume decision with NO serialization at all —
        unlike ``attach()``, which folds its whole ACTIVE/PAUSED/takeover/
        resume-from-row/spawn tree under ``self._get_session_lock(chat_id)``
        (see that method's docstring for the double-spawn bug that lock
        closes). A fresh chat_id (never attached) or a post-restart row with
        no LiveSession yet could hit ``attach()`` (WS connect) and
        ``send_user_message()`` (e.g. an inbound webhook) concurrently: both
        would read ``self._live.get(chat_id)`` as ``None``, both would find
        no foreign owner, and both would independently resume-from-row or
        ``_spawn_live`` — two runners for one chat_id, one of them orphaned.
        Wrapping the same decision in the same per-chat_id lock as
        ``attach()`` — and RE-CHECKING ``self._live`` after acquiring it —
        closes this the same way: whichever caller gets the lock second
        simply observes the first caller's now-live (or now-resumed)
        session instead of racing its own spawn. Lock ordering is preserved
        (``_session_lock`` acquired before any ``_resume_lock`` acquisition
        inside ``_resume_live``, never the reverse), matching ``attach()``'s
        existing order, so no new deadlock is introduced.
        """
        # Refused once the drain is armed: this method resumes a PAUSED
        # session (and spawns one from a repo row), so a message landing
        # behind the drain would wake a session it has already paused.
        self._refuse_if_shutting_down("deliver a message")

        # Fast path only: a duplicate this process already accepted is dropped
        # before it can spawn a sandbox. The authoritative check is the atomic
        # claim at the persist below — this one is a check-then-act and cannot
        # be relied on alone.
        if client_msg_id and (
            self._already_accepted(chat_id, client_msg_id)
            or self._repo.get_message_by_client_msg_id(chat_id, client_msg_id) is not None
        ):
            logger.info(
                "dropping duplicate user_msg for %s (client_msg_id=%s already accepted)",
                chat_id,
                client_msg_id,
            )
            return
        await self._refuse_if_job_session_busy(chat_id, turn_id)
        await self._refuse_revoked_main_conversation(chat_id)
        await self._refuse_if_computers_off(chat_id, self._live.get(chat_id))
        channel_seat = await self._guard_channel_delivery(chat_id, turn_id, sender_email)
        if turn_id is None and not channel_seat and is_clear_command(text):
            return await self.clear_context(chat_id, sender_email=sender_email, client_msg_id=client_msg_id)
        if content_refusal(text) is not None:
            resident = self._live.get(chat_id)
            sender = sender_email or (resident.user_email if resident is not None else "")
            await self._enforce_sender_limits(sender, chat_id, resident, text=text)
        await self.renew_conversation_segment(chat_id)
        live = self._live.get(chat_id)
        if live is not None:
            await self._durable.verify_dispatchable(live)
        if live is None:
            async with self._get_session_lock(chat_id):
                # Re-check: attach() (or another send_user_message call) may
                # have already spawned/resumed this session while we waited
                # for the lock — use its result instead of racing a second
                # spawn.
                live = self._live.get(chat_id)
                if live is not None and live.state == SessionState.PAUSED:
                    # Vanishingly unlikely (attach()/_resume_from_row/_spawn_live
                    # all leave state ACTIVE), but cheap to handle defensively.
                    await self._resume_live(live)
                elif live is None:
                    # Not local. Before racing to spawn/resume a (possibly
                    # duplicate) runner here, wave-2F task 4: find out whether a
                    # DIFFERENT gateway already owns this session's routing lease —
                    # if so, this message must be FORWARDED to it via the
                    # chat-in:{chat_id} coordination stream instead of spawning a
                    # second runner in this process. `owner is None` (unclaimed —
                    # a fresh session's attach() race, or a session that never
                    # started) or `owner == this_gw` (stale/edge case — e.g. this
                    # process's own lease outlived its LiveSession somehow) both
                    # fall through to the EXISTING resume/spawn/SessionNotFound
                    # story below, unchanged from before this task. Under the
                    # default `memory` backend `owner` can never differ from
                    # `this_gw` (single process — see app.chat.inbound's module
                    # docstring), so this branch is simply never taken there.
                    this_gw = routing.this_gateway_id()
                    owner = await asyncio.to_thread(routing.owner_of, chat_id)
                    if owner is not None and owner != this_gw and turn_id is not None:
                        raise SessionNotFound(chat_id)
                    if owner is not None and owner != this_gw:
                        # The forwarded path persists inside
                        # produce_inbound_user_message, which makes its own
                        # claim — pass the id rather than claiming here, or the
                        # two would fight over the same key and the message
                        # would be dropped by its own forward.
                        message_id = await self._forward_inbound_message(
                            chat_id,
                            text,
                            sender_email=sender_email,
                            slack_origin=slack_origin,
                            client_msg_id=client_msg_id,
                            reply_origin=reply_origin,
                            **({"response_format": response_format} if response_format is not None else {}),
                        )
                        # The same-process dedup fallback the claim fails
                        # open to (review on #2701): recorded after a
                        # successful forward exactly as after a local persist.
                        self._note_accepted(chat_id, client_msg_id)
                        return message_id
                    # Post-restart: no LiveSession in memory, but repo row may have sandbox refs.
                    try:
                        await self._durable.prepare(chat_id)
                        session = self._repo.get_session(chat_id)
                        if session is not None and session.sandbox_id is not None and session.runner_pid is not None:
                            live = await self._resume_from_row(session)
                            if live is None:
                                session = self._repo.get_session(chat_id)
                                if session is not None:
                                    live = await self._spawn_live(session)
                    except Exception as exc:
                        self._note_chat_start_failure(chat_id, exc)
                        raise
                    # After recovery attempt, re-fetch from _live
                    live = self._live.get(chat_id)
        elif live.state == SessionState.PAUSED:
            # Resume on-demand: PAUSED live session (Slack DM after hours, web race).
            await self._resume_live(live)
        if live is None or live.handle is None or live.state == SessionState.DEAD:
            raise SessionNotFound(chat_id)
        # SR-10: key all per-user budget/rate checks on the actual SENDER,
        # not the session owner — each co-driver has their own daily/rate window.
        if channel_seat:
            live.channel_seat = True
            live.user_email = str(sender_email)
        sender = sender_email or live.user_email
        await self._enforce_sender_limits(sender, chat_id, live, text=text)
        # TEAG-214 Devin finding ("Idle turns bypass concurrency cap"): the
        # cap was only ever checked at create_session — a NEW row. A session
        # already exempt from the cap (idle, or awaiting_answer) was never
        # re-checked at the one other moment it starts counting: THIS send
        # resuming it into a running turn. Cycling through several
        # previously-idle conversations instead of creating new ones let a
        # reader hold more concurrent sessions than the cap allows.
        reserved = await self._enforce_concurrency_cap_on_resume(sender, chat_id, live)
        # Everything below either delivers this send (setting turn_in_flight,
        # which is what session_counts_toward_cap counts from then on) or
        # fails before that — the reservation above must be released either
        # way, on every return/raise path, which is what this try/finally is
        # for (Devin review follow-up: "Concurrent resumes exceed
        # conversation cap" — see _enforce_concurrency_cap_on_resume).
        try:
            await self._require_current_session_plugins(live, may_replace=True)
            if _turn_gated(live):
                # B5a: a companion turn is refused BEFORE it is persisted when
                # the reader may no longer hold it (access, switch, chat_enabled,
                # pin, version) or the sender is not the session's owner.
                await self._companion_gate(chat_id, sender, live, stage="turn")
            # The one authoritative gate. Taken HERE — after the limit checks and
            # every path that can still raise, immediately before the row is
            # written — so it is never burned by a send that did not persist.
            if not await claim_user_message(chat_id, client_msg_id):
                # Claimed elsewhere — but a claim only says a producer is AT it,
                # not that its row committed. Only a row makes this a duplicate;
                # otherwise the caller must wait it out (round 10). The frozen
                # DuckDB backend has no column to look up and answers None: there
                # the process cache above already vouches for a finished submit,
                # so a refused claim without it really is one still in flight.
                existing = self._repo.get_message_by_client_msg_id(chat_id, client_msg_id) if client_msg_id else None
                if existing is None:
                    raise UserMessageClaimBusy(chat_id, client_msg_id)
                logger.info(
                    "dropping duplicate user_msg for %s (client_msg_id=%s already persisted as %s)",
                    chat_id,
                    client_msg_id,
                    existing.id,
                )
                self._note_accepted(chat_id, client_msg_id)
                return
            # Minted HERE, before the user row is persisted, so the row, the
            # turn span, the frames, the assistant row and usage_turns all agree
            # on one id (spec 3.2) — this is the one delivery path that persists
            # the user row itself, so it is the only place that CAN mint before
            # persist. ``_deliver_local_user_message`` reuses it instead of
            # minting its own.
            turn_id = turn_id or str(uuid4())
            try:
                with _fenced_by_agent(live.agent_id):
                    user_message = self._repo.append_message(
                        session_id=chat_id,
                        role="user",
                        content=text,
                        sender_email=sender_email or live.user_email,
                        turn_id=turn_id,
                        client_msg_id=client_msg_id,
                    )
                # "A question was asked" — recorded HERE, at the persist, because
                # this is where it is true regardless of who asked or from what.
                # It used to be written only by the browser
                # (chat_onboarding.js's onUserMessage), which made it the one
                # milestone in the journey that was NOT surface-agnostic: a
                # question asked from Slack, the CLI, MCP or the agent API left
                # the checklist saying "Ask your first question" forever, and so
                # did any page where the onboarding module was not loaded. The
                # module's own contract says milestones belong on the endpoint
                # that carries out the action; this one had drifted off it.
                # Best-effort by construction — `mark_journey_by_email` swallows.
                mark_journey_by_email(sender_email or live.user_email, first_asked=True)
            except DuplicateClientMessage:
                # The row's own unique index (migration 0133) says this submit
                # was persisted already — the claim above had forgotten it (its
                # hour-long lease, or a restart of the process cache), which a
                # Resend of a long-standing "Not sent" bubble can outlive. Dropped
                # like a claim-refused duplicate: the client is acknowledged with
                # ``duplicate: true`` and keeps its bubble (review on #2701,
                # round 9). The claim stays taken — it now tells the truth.
                logger.info(
                    "dropping duplicate user_msg for %s (client_msg_id=%s already persisted)",
                    chat_id,
                    client_msg_id,
                )
                self._note_accepted(chat_id, client_msg_id)
                return None
            except Exception:
                # Hand the claim back: the row does not exist, so the client's
                # retry must not be mistaken for a duplicate of it.
                await release_user_message_claim(chat_id, client_msg_id)
                raise
            message_id = getattr(user_message, "id", None)
            # From here on the row EXISTS: anything that fails below is reported
            # as persisted-but-undelivered, never as a plain delivery failure the
            # client would answer by resending (review on #2701).
            try:
                _unarchive_after_user_message(self._repo, chat_id)
                self._note_accepted(chat_id, client_msg_id)
                # F2d (audit-full-coverage plan, Task 6): the manager's single user_msg
                # ingress point — every surface (web WS, Slack, agent runtime, headless)
                # funnels through send_user_message, so one write here covers them all.
                # Metadata only, per the plan's content-never-metadata-always rule: the
                # message length, never the text itself.
                write_audit(
                    user_email=sender,
                    action="chat.user_message",
                    details={"session_id": chat_id, "chars": len(text)},
                )
                _record_message_sent(chat_id, live.surface, sender, message_id, len(text), turn_id)
                self._emit_chat_message_event(chat_id=chat_id, surface=live.surface, sender=sender)
                # The persisted user row's id goes onto the turn record (spec 3.2);
                # the forwarded (produce_inbound_user_message) path threads the
                # same id through its own persisted row via the chat-in entry's
                # message_id (#2365 review).
                await self._deliver_local_user_message(
                    live,
                    text,
                    message_id=message_id,
                    turn_id=turn_id,
                    sender_email=sender,
                    **({"response_format": response_format} if response_format is not None else {}),
                )
            except ChatShuttingDown:
                raise
            except RunDispatchRefused:
                raise
            except SessionRuntimeUnavailable as exc:
                exc.persisted = True
                exc.persisted_message_id = message_id
                exc.client_msg_id = client_msg_id
                raise
            except inbound.InboundPublishFailed as e:
                e.persisted_message_id = message_id  # type: ignore[attr-defined]
                e.client_msg_id = client_msg_id  # type: ignore[attr-defined]
                raise
            except Exception as e:
                raise UserMessagePersistedButUndelivered(message_id, client_msg_id) from e
            return message_id
        finally:
            if reserved:
                self._release_resume_reservation(chat_id)

    async def _guard_channel_delivery(self, chat_id: str, turn_id: str | None, sender_email: str | None) -> bool:
        session = await asyncio.to_thread(self._repo.get_session, chat_id)
        if session is None or not getattr(session, "channel_thread_id", None):
            return False
        from app.chat import channel_turns

        await asyncio.to_thread(channel_turns.assert_deliverable, session, turn_id, sender_email)
        return True

    async def poll_busy_claim(self, chat_id: str, client_msg_id: str | None) -> str:
        """How a submit id another producer held (``UserMessageClaimBusy``)
        stands now — WITHOUT a fresh ``send_user_message``: every attempt of
        that re-runs the sender-limit accounting, so waiting by re-sending
        let one submit eat its sender's hourly quota and end in a false
        refusal (review on #2701, round 11).

        ``"landed"``: its row exists (or this process accepted it) — a
        confirmed duplicate. ``"released"``: nobody holds the claim any more
        (the other producer failed and let go) — a fresh attempt is due.
        ``"busy"``: still held, keep waiting.
        """
        if client_msg_id and self._already_accepted(chat_id, client_msg_id):
            return "landed"
        if client_msg_id and self._repo.get_message_by_client_msg_id(chat_id, client_msg_id) is not None:
            self._note_accepted(chat_id, client_msg_id)
            return "landed"
        if not await is_user_message_claimed(chat_id, client_msg_id):
            return "released"
        return "busy"

    def current_turn_id(self, chat_id: str) -> str | None:
        """The id of the turn most recently DELIVERED for ``chat_id``, or
        ``None`` when no live session/turn is held here.

        Read synchronously right after ``send_user_message`` it is the id of
        the turn the caller just sent — which is what
        `app/api/agent_sessions.py` captures, to recognise its own turn's
        frames and to name it in a lease-loss ``cancel(expected_turn_id=...)``.
        It is NOT necessarily the turn the runner is executing: a message
        delivered while another turn runs waits behind it
        (``LiveSession.turns_undone``).
        """
        live = self._live.get(chat_id)
        return live.turn_id if live is not None else None

    async def _broadcast_steering_result(self, live: LiveSession, frame: dict) -> None:
        from app.chat.steering_state import persist_steering_result

        try:
            canonical = await asyncio.to_thread(persist_steering_result, self._repo, live.chat_id, frame)
        except Exception:
            logger.exception("steering outcome could not be recorded for %s", live.chat_id)
            canonical = {**frame, "status": "unconfirmed", "reason": "outcome_not_recorded"}
        if canonical is not None:
            await self._broadcast(live, canonical)

    async def deliver_background_update(self, job_id: str, update_id: str, *, forwarded: bool = False) -> None:
        from app.chat import agent_jobs, copilot_background_runs
        from app.chat.critical_threads import critical_thread
        from app.chat.steering_state import steering_parts
        from src.repositories.copilot_background_runs_pg import BackgroundRunRefused

        binding = await asyncio.to_thread(copilot_background_runs.job_binding, job_id)
        if binding is None or not binding.get("current_session_id"):
            return
        chat_id = binding["current_session_id"]
        live = self._live.get(chat_id)
        if live is None or live.handle is None:
            owner = await asyncio.to_thread(routing.owner_of, chat_id)
            if not forwarded and owner is not None and owner != routing.this_gateway_id():
                await copilot_background_runs.wake_update(job_id, update_id)
            return
        bound = await asyncio.to_thread(agent_jobs.protocol().get_binding, job_id)
        if bound is None or bound.get("chat_id") != chat_id or not bound.get("turn_id"):
            return
        turn_id = bound["turn_id"]
        async with live._stdin_lock:
            if (
                live.fenced
                or live.quiescing
                or live.state != SessionState.ACTIVE
                or not live.turn_in_flight
                or not live.turns_undone
                or live.turns_undone[0] != turn_id
                or live.handle is None
                or live.owner_generation is None
            ):
                return
            handle = live.handle
            runner_generation = live.runner_generation
            owner_generation = live.owner_generation
            update = await asyncio.to_thread(
                copilot_background_runs.repository().claim_update, job_id, update_id, chat_id, turn_id, owner_generation
            )
            if update is None:
                return
            parts = steering_parts(update["text"], turn_id, update_id)
            parts[0]["background_update"] = {
                "v": 1,
                "run_id": binding["run_id"],
                "parent_session_id": binding["parent_session_id"],
                "parent_turn_id": update["parent_turn_id"],
            }
            session = await asyncio.to_thread(self._repo.get_session, chat_id)
            if session is None:
                return
            await asyncio.to_thread(
                self._repo.append_message,
                session_id=chat_id,
                role="user",
                content=update["text"],
                sender_email=session.user_email,
                turn_id=turn_id,
                client_msg_id="steer:" + update_id,
                parts=parts,
            )
            result = {"type": "steer_result", "turn_id": turn_id, "client_msg_id": update_id}
            claim = None
            try:
                claim = await critical_thread(
                    copilot_background_runs.hold_update_claim,
                    binding,
                    update_id,
                    chat_id,
                    turn_id,
                    owner_generation,
                    (handle.sandbox_id, handle.pid, 3),
                    on_cancel=lambda held: held.release(),
                )
                if (
                    self._live.get(chat_id) is not live
                    or live.handle is not handle
                    or live.runner_generation != runner_generation
                    or live.owner_generation != owner_generation
                    or live.fenced
                    or live.quiescing
                    or not live.turn_in_flight
                    or not live.turns_undone
                    or live.turns_undone[0] != turn_id
                ):
                    raise RuntimeError("background_owner_changed")
                frame = {"type": "steer", "turn_id": turn_id, "text": update["text"], "client_msg_id": update_id}
                handle.stdin.write((json.dumps(frame) + "\n").encode())
                await asyncio.wait_for(handle.stdin.drain(), timeout=_STDIN_DELIVERY_TIMEOUT_S)
            except BackgroundRunRefused:
                await self._broadcast_steering_result(live, {**result, "status": "rejected", "reason": "too_late"})
            except (OSError, RuntimeError, TimeoutError):
                await self._broadcast_steering_result(
                    live, {**result, "status": "unconfirmed", "reason": "delivery_unconfirmed"}
                )
            finally:
                if claim is not None:
                    await critical_thread(claim.release)

    async def _background_deadline(self, binding: dict) -> None:
        from app.chat.agent_run_cancel import request_cancel

        deadline = datetime.fromisoformat(binding["limits"]["deadline_at"])
        await asyncio.sleep(max(0, (deadline - datetime.now(UTC)).total_seconds()))
        await asyncio.to_thread(request_cancel, binding["run_id"], binding["actor_user_id"])

    def _ensure_background_deadline(self, live: LiveSession, binding: dict) -> None:
        name = "copilot-background-deadline:" + binding["job_id"]
        if not any(task.get_name() == name and not task.done() for task in live.tasks):
            live.tasks.append(asyncio.create_task(self._background_deadline(binding), name=name))

    async def schedule_background_updates(self, job_id: str) -> None:
        from app.chat import copilot_background_runs

        binding = await asyncio.to_thread(copilot_background_runs.job_binding, job_id)
        if binding is None:
            return
        live = self._live.get(binding.get("current_session_id"))
        if live is None:
            return

        async def drain() -> None:
            current = await asyncio.to_thread(copilot_background_runs.job_binding, job_id)
            if current is not None:
                for update in current["updates"]:
                    if update["state"] == "requested" and update["phase"] in ("queued", "pending"):
                        await self.deliver_background_update(job_id, update["update_id"])

        name = "copilot-background-updates:" + job_id
        if not any(task.get_name() == name and not task.done() for task in live.tasks):
            live.tasks.append(asyncio.create_task(drain(), name=name))

    async def _maintain_background_workers(self) -> None:
        from sqlalchemy.exc import SQLAlchemyError

        from app.chat import copilot_background_runs
        from app.chat.critical_threads import critical_thread
        from src.repositories.copilot_background_runs_pg import BackgroundRunRefused

        for bound in self._agent_job_turns.running_here(routing.this_gateway_id()):
            binding = await asyncio.to_thread(copilot_background_runs.job_binding, bound.job_id)
            if binding is None:
                continue
            claim = None
            try:
                claim = await critical_thread(
                    copilot_background_runs.hold_worker_root, binding, on_cancel=lambda held: held.release()
                )
            except (BackgroundRunRefused, OSError, ValueError, TypeError, SQLAlchemyError):
                await asyncio.to_thread(agent_run_cancel.request_cancel, binding["run_id"], binding["actor_user_id"])
                continue
            finally:
                if claim is not None:
                    await critical_thread(claim.release)
            for update in binding["updates"]:
                if update["state"] == "requested" and update["phase"] in ("queued", "pending"):
                    await self.deliver_background_update(binding["job_id"], update["update_id"])
                elif update["phase"] == "native_attempt":
                    await asyncio.to_thread(
                        copilot_background_runs.update_receipt, binding["job_id"], update["update_id"]
                    )

    async def steer(
        self,
        chat_id: str,
        turn_id: str,
        text: str,
        *,
        sender_email: str,
        client_msg_id: str,
        forwarded: bool = False,
    ) -> None:
        from app.chat.steering import SteeringRefused, require_steering_turn, steering_supported
        from app.chat.steering_state import steering_of, steering_parts

        if (
            not isinstance(text, str)
            or not text.strip()
            or len(text) > 20000
            or not isinstance(turn_id, str)
            or not 1 <= len(turn_id) <= 64
            or not isinstance(client_msg_id, str)
            or not 1 <= len(client_msg_id) <= 64
        ):
            raise SteeringRefused("invalid_update")
        if not await asyncio.to_thread(steering_supported, self, self._repo, chat_id, sender_email):
            raise SteeringRefused("unsupported")
        user = await asyncio.to_thread(require_steering_turn, self._repo, chat_id, sender_email, turn_id)
        live = self._live.get(chat_id)
        if live is None or live.handle is None:
            owner = await asyncio.to_thread(routing.owner_of, chat_id)
            if not forwarded and owner is not None and owner != routing.this_gateway_id():
                await inbound.publish_control(
                    chat_id,
                    "steer",
                    extra={"turn_id": turn_id, "text": text, "sender": sender_email, "client_msg_id": client_msg_id},
                )
                return
            raise SteeringRefused("too_late")
        try:
            await enforce_sender_limits(self._repo, self._config, sender_email, chat_id, text=text)
        except RuntimeError as exc:
            raise SteeringRefused(str(exc)) from exc
        result = {"type": "steer_result", "turn_id": turn_id, "client_msg_id": client_msg_id}
        async with live._stdin_lock:
            if await asyncio.to_thread(
                routing.owner_of, chat_id
            ) != routing.this_gateway_id() or not await self._durable.still_owner(live):
                raise SteeringRefused("owner_changed")
            await asyncio.to_thread(require_steering_turn, self._repo, chat_id, sender_email, turn_id)
            if (
                not live.turn_in_flight
                or not live.turns_undone
                or live.turns_undone[0] != turn_id
                or live.handle is None
                or live.fenced
                or live.quiescing
                or live.state != SessionState.ACTIVE
            ):
                raise SteeringRefused("too_late")
            handle = live.handle
            runner_generation = live.runner_generation
            owner_generation = live.owner_generation
            stored_id = f"steer:{client_msg_id}"
            existing = self._repo.get_message_by_client_msg_id(chat_id, stored_id)
            if existing is not None:
                outcome = steering_of(existing)
                if (
                    outcome is None
                    or existing.turn_id != turn_id
                    or str(existing.sender_email).lower() != str(user["email"]).lower()
                    or existing.content != text
                ):
                    raise SteeringRefused("client_msg_id_conflict")
                await self._broadcast_steering_result(live, {"type": "steer_result", **outcome.model_dump()})
                return
            with _fenced_by_agent(live.agent_id):
                message = self._repo.append_message(
                    session_id=chat_id,
                    role="user",
                    content=text,
                    sender_email=str(user["email"]),
                    turn_id=turn_id,
                    client_msg_id=stored_id,
                    parts=steering_parts(text, turn_id, client_msg_id),
                )
            log_safe(
                user_id=str(user["id"]),
                action="chat.user_message",
                resource=f"session:{chat_id}",
                params={"session_id": chat_id, "turn_id": turn_id, "chars": len(text), "steering": True},
            )
            await self._broadcast(live, {**result, "status": "requested", "message_id": message.id})
            owner = await asyncio.to_thread(routing.owner_of, chat_id)
            durable_owner = await self._durable.still_owner(live)
            if owner != routing.this_gateway_id() or not durable_owner:
                await self._broadcast_steering_result(live, {**result, "status": "rejected", "reason": "owner_changed"})
                return
            if (
                self._live.get(chat_id) is not live
                or not live.turn_in_flight
                or not live.turns_undone
                or live.turns_undone[0] != turn_id
                or live.fenced
                or live.quiescing
                or live.state != SessionState.ACTIVE
                or live.handle is not handle
                or live.runner_generation != runner_generation
                or live.owner_generation != owner_generation
            ):
                await self._broadcast_steering_result(live, {**result, "status": "rejected", "reason": "too_late"})
                return
            frame = {"type": "steer", "turn_id": turn_id, "text": text, "client_msg_id": client_msg_id}
            try:
                handle.stdin.write((json.dumps(frame) + "\n").encode("utf-8"))
                await asyncio.wait_for(handle.stdin.drain(), timeout=_STDIN_DELIVERY_TIMEOUT_S)
            except Exception:
                await self._broadcast_steering_result(
                    live, {**result, "status": "unconfirmed", "reason": "delivery_unconfirmed"}
                )

    async def cancel(
        self,
        chat_id: str,
        *,
        expected_turn_id: str | None = None,
        run_id: str | None = None,
        running_only: bool = False,
    ) -> str:
        """Cancel ``chat_id``'s in-flight turn. Returns what happened, one of
        :data:`CANCEL_DELIVERED`, :data:`CANCEL_TURN_CHANGED`,
        :data:`CANCEL_PUBLISHED` or :data:`CANCEL_NO_RUNNER`.

        ``expected_turn_id`` makes this "cancel THAT turn, or nothing": the id
        is checked against the turns the runner still owes a ``done``
        (``live.turns_undone``) while holding ``_stdin_lock``,
        the same lock a new turn holds while installing its own id
        (``_deliver_local_user_message``). A caller that checked the id itself
        and then called this would be checking outside the lock — a
        replacement turn can take the lock in between and be cancelled in
        place of the one the caller meant (Devin review round 5). A turn that
        is still outstanding gets a cancel frame naming it: the runner
        interrupts it if it is the one executing, or drops it unstarted if it
        is still queued behind another turn — never the other turn (an
        untargeted cancel interrupted whatever ran, so a turn that lost its
        lease while queued stopped the turn ahead of it and then ran anyway).
        A turn that already finished (its ``done`` is in) is
        ``CANCEL_TURN_CHANGED``, never a cancel announced after its answer. Omitted, the
        behaviour is exactly as before: cancel whatever is running.

        Multi-replica gate lift: a REST/webhook cancel (e.g. the Slack
        Stop button — a load-balanced HTTP POST) can land on a replica
        that does NOT host the session. If a DIFFERENT live gateway owns
        the routing lease, forward a ``control:cancel`` over the
        ``chat-in:{chat_id}`` stream so the OWNER's inbound consumer runs
        its local cancel (raises ``InboundPublishFailed`` if the publish
        itself fails — a silently dropped Stop is worse than a visible
        error). No owner / self-owned with no live entry stays the prior
        idempotent no-op. Under the default ``memory`` backend ``owner``
        can never differ from ``this_gw`` (single process), so behavior
        there is byte-for-byte unchanged.
        """
        live = self._live.get(chat_id)
        if live is None or live.handle is None:
            if live is None:
                this_gw = routing.this_gateway_id()
                owner = await asyncio.to_thread(routing.owner_of, chat_id)
                if owner is not None and owner != this_gw:
                    target = {
                        k: v
                        for k, v in {
                            "turn_id": expected_turn_id,
                            "run_id": run_id,
                            "running_only": "1" if running_only else None,
                        }.items()
                        if v
                    }
                    await inbound.publish_control(chat_id, "cancel", **({"extra": target} if target else {}))
                    return CANCEL_PUBLISHED
            return CANCEL_NO_RUNNER
        frame: dict = {"type": "cancel"}
        if expected_turn_id is not None:
            frame["turn_id"] = expected_turn_id
        payload = json.dumps(frame) + "\n"
        async with live._stdin_lock:
            if running_only and not live.turns_undone:
                return CANCEL_NOT_RUNNING
            # Inside the lock, never before it: this is the only point at
            # which "the turn I mean is still outstanding" is still true when
            # the cancel frame goes out.
            # Only a turn the runner still owes a `done` can be cancelled: once
            # its `done` is in, it answered, and a late caller (a delayed
            # lease-loss check) must not announce a cancellation after the fact.
            if expected_turn_id is not None and expected_turn_id not in live.turns_undone:
                logger.info(
                    "cancel for %s skipped — turn %s is no longer running or queued (executing: %s)",
                    chat_id,
                    expected_turn_id,
                    _executing_turn_id(live),
                )
                return CANCEL_TURN_CHANGED
            live.handle.stdin.write(payload.encode("utf-8"))
            await live.handle.stdin.drain()
        # Synthetic tool_result so the agent's conversation history reflects
        # the cancellation (per spec § Lifecycle "On cancellation").  Without
        # this, the next user_msg lands in a dangling tool_call context and
        # the model can hallucinate a result.  Persisted to chat_messages so
        # crash-respawn replay sees it too.
        synthetic = {
            "type": "tool_result",
            "tool": "_cancel",
            "result": {"cancelled": True},
        }
        # Labelled with the turn being cancelled, which is not the executing
        # one when the target is still queued.
        if expected_turn_id is not None:
            synthetic["turn_id"] = expected_turn_id
        await self._broadcast(live, synthetic)
        self._repo.append_message(
            session_id=chat_id,
            role="assistant",
            content="",
            tool_calls=[{"cancelled": True}],
        )
        cancelled_frame: dict = {"type": "cancelled"}
        if expected_turn_id is not None:
            cancelled_frame["turn_id"] = expected_turn_id
        await self._broadcast(live, cancelled_frame)
        # The turn is still in flight here — the runner has the cancel on its
        # stdin and answers with its own ``done``. Record WHY it will end so
        # that ``done`` publishes idle/cancelled rather than idle/completed;
        # the publish itself is a no-op until the state actually moves. The
        # outcome slot belongs to the last delivered turn, so a cancel aimed at
        # an earlier one that is still running leaves it alone.
        if expected_turn_id is None or expected_turn_id == live.turn_id:
            self._note_turn_outcome(live, "cancelled")
        self._publish_status(live)
        return CANCEL_DELIVERED

    async def _remote_kill(self, chat_id: str, *, reason: str) -> None:
        """Execute a ``control:kill`` forwarded by a NON-owning gateway.

        Harvest FIRST, then tear down (PR #2487 review): a delete (or any
        other teardown request) that lands on a replica which does not own
        the routing lease cannot reach the sandbox at all — its own
        ``harvest_session_now`` sees no local ``LiveSession`` and returns
        ``not_live`` — after which :meth:`kill` merely forwards the control
        here. Without this harvest the owner destroys the sandbox and every
        unharvested file in ``outputs/`` is gone for good, with no path that
        could ever recover it.

        Same best-effort posture as the rest of teardown: the harvest never
        raises (see :meth:`harvest_session_now`), and a skipped one (no
        object store, no sandbox handle, already at the session cap) still
        proceeds straight to the kill. Already-harvested files are skipped
        by ``object_key``, so the common case — a session whose last turn
        already harvested — costs one directory listing.
        """
        await self.harvest_session_now(chat_id)
        await self.kill(chat_id, reason=reason)

    def is_live_here(self, chat_id: str) -> bool:
        """Whether THIS process holds ``chat_id``'s runner — the one case a
        release from here frees the session's concurrency slot."""
        return chat_id in self._live

    def archive_abandoned_session(self, chat_id: str) -> None:
        self._repo.archive_session(chat_id)

    async def kill(self, chat_id: str, *, reason: str, revoke_preview_tokens: bool = True) -> None:
        """Tear ``chat_id`` down (or forward a control:kill to its owner).

        ``revoke_preview_tokens=False`` is the narrow release a caller uses
        when the reader is only LEAVING this session for another (open-in-
        full-chat): the runner goes, but the reader's ``data-app-preview:*``
        grants — minted across their chats — are left alone.

        Locking (wave-2F final review F2): the whole body runs under
        ``self._get_session_lock(chat_id)`` — the same per-chat_id lock
        ``attach()`` and ``send_user_message()`` hold across their
        spawn/resume/takeover decision trees. Without it, a kill landing
        inside a takeover's spawn window popped the state=NEW stub from
        ``self._live`` and tore down nothing (handle still None), after
        which the completing spawn registered an ACTIVE handle and
        ``set_sandbox_ref``'d it onto the already-archived row — a leaked,
        untracked, billable sandbox. Under the lock, a kill racing an
        in-flight attach/takeover simply waits for it to settle and then
        tears the fully-registered session down normally. (The
        ``_resume_live``-via-consumer respawn path doesn't hold this lock;
        ``_respawn_fresh``'s post-spawn re-check is the second layer that
        covers it.)

        Deadlock audit: no caller of kill() holds this session lock —
        REST/Slack teardown handlers, ``shutdown()``, the reaper
        (``_reap_once``), ``_pause_live``'s failure fallback,
        ``_on_all_sinks_gone`` (fires kill as a
        detached task), and the inbound consumer's ``control:kill`` branch
        all call in lock-free; attach()/send_user_message (the lock's other
        holders) never call kill() while holding it.
        """
        async with self._get_session_lock(chat_id):
            await self._kill_locked(chat_id, reason=reason, revoke_preview_tokens=revoke_preview_tokens)

    async def _persist_interrupted_message(
        self, live: LiveSession, *, reason: str, content: str, marker: dict[str, str] | None = None
    ) -> bool:
        """Persist one assistant row for a turn that did not end normally:
        ``tool_calls=[{"interrupted": True, "reason": reason}]`` ahead of the
        ordered ``parts`` of whatever tool calls the turn had already made
        (#1973), so the row still reflects real work alongside the note.

        The ONE call site both ``_partial_save`` (a forced teardown — any of
        ``kill()``'s several independent triggers) and the ``error``-frame
        handler below (a graceful in-turn stop — QuestionGate/ApprovalGate's
        own timeout) go through, so a turn cut short by EITHER path renders
        through the identical marker shape on reload — ``_isInterruptedRow``
        in chat.js is the one client-side reader of it (#2834 / TEAG-215).

        Returns whether the row was actually written. The write is still
        best-effort (a failure here must never abort the caller's teardown),
        but the caller needs to know whether it landed: the ``error``-frame
        handler below sets ``live.turn_interrupted_notice_persisted`` only on
        a ``True`` return — a swallowed failure that still set the flag
        would tell a racing ``kill()`` this turn already has a durable row
        when it does not, and ``_partial_save`` would then skip its own
        persist and leave the turn with none at all.
        """
        parts = build_message_parts(live.turn_buffer) if live.turn_buffer else None
        tool_calls: list[dict] = [{"interrupted": True, "reason": reason, **(marker or {})}]
        if parts:
            tool_calls.extend(parts_to_tool_calls(parts) or [])
        try:
            stored = await self._append_assistant(
                live,
                interrupted_reason=reason,
                content=content,
                tool_calls=tool_calls,
                parts=parts,
                tokens_in=None,
                tokens_out=None,
                model=None,
                # #2365 review: the user row of this same turn was persisted
                # with a turn_id (send_user_message / produce_inbound_user_
                # message mint one before persist) -- this row must share
                # it, or a reload can never rate it or join it to its own
                # turn in the corpus export. None when a caller reaches here
                # with no live turn ever delivered (turn_id defaults to
                # None); the frozen DuckDB backend accepts and drops the
                # value regardless (A3, same as the normal assistant write
                # above this method).
                turn_id=self._interrupted_turn_id(live),
            )
        except Exception:
            # Teardown/mid-turn persistence is best-effort throughout — a
            # failed write must not abort the rest of the caller (kill's
            # sandbox destroy / lease release, or the still-live frame pump).
            logger.exception("interrupted-turn persist failed for %s (reason=%s)", live.chat_id, reason)
            return False
        return stored

    async def _persist_turn_failure(self, live: LiveSession, turn_id: str | None) -> None:
        kind = live.turn_error_kind
        if (
            not kind
            or kind in _UNPERSISTED_TURN_ERRORS
            or not live.turn_in_flight
            or live.turn_last_assistant is not None
            or live.turn_interrupted_notice_persisted
            or self._agent_job_turns.get(live.chat_id, turn_id) is not None
        ):
            return
        await self._persist_interrupted_message(
            live,
            reason=TURN_FAILED_REASON,
            content="",
            marker={"error_kind": kind, "error_message": live.turn_error_message or kind},
        )

    async def _save_crashed_lifetime(self, live: LiveSession, *, reason: str = crash_recovery.CRASH_REASON) -> None:
        if not live.turn_in_flight and not live.turn_buffer:
            return
        pump = live.current_pump
        if pump is not None and not pump.done() and pump is not asyncio.current_task():
            await asyncio.wait({pump}, timeout=_CRASH_PUMP_DRAIN_SEC)
        if not live.turn_in_flight and not live.turn_buffer:
            return
        turn_id = self._interrupted_turn_id(live)
        if turn_id:
            live.turn_sandbox_restarts[turn_id] = live.turn_sandbox_restarts.get(turn_id, 0) + 1
        if self._durable.tracks(live, turn_id):
            return
        if live.turn_interrupted_notice_persisted:
            del live.turn_buffer[: live.turn_interrupted_notice_frames]
            live.turn_interrupted_notice_frames = 0
            if not live.turn_buffer:
                return
        partial = "".join(f.get("text", "") for f in live.turn_buffer if f.get("type") == "token").strip()
        if await self._persist_interrupted_message(live, reason=reason, content=partial):
            live.turn_buffer.clear()

    def _interrupted_turn_id(self, live: LiveSession) -> str | None:
        return _executing_turn_id(live)

    async def _append_assistant(
        self, live: LiveSession, *, interrupted_reason: str | None = None, **message: Any
    ) -> bool:
        stored = await self._store_assistant(live, interrupted_reason=interrupted_reason, **message)
        if stored and (not interrupted_reason or _counts_as_answer(interrupted_reason, message)):
            await self._note_away_reply(live)
        return stored

    async def _store_assistant(
        self, live: LiveSession, *, interrupted_reason: str | None = None, **message: Any
    ) -> bool:
        turn_id = message.get("turn_id")
        if self._durable.tracks(live, turn_id):
            payload = {key: message.get(key) for key in _ASSISTANT_MESSAGE_FIELDS}
            payload["content"] = message.get("content", "")
            result = await self._durable.finalize(
                live,
                turn_id,
                "stopped"
                if interrupted_reason == "stopped_by_user"
                else "interrupted"
                if interrupted_reason
                else "completed",
                interrupted_reason,
                payload,
            )
            if result.status in (FINALIZE_APPLIED, FINALIZE_ALREADY):
                self._note_engine_answer(live.chat_id)
                return True
            if result.status in (FINALIZE_FENCED, FINALIZE_FAILED):
                logger.warning("session %s: dropped a write for turn %s (%s)", live.chat_id, turn_id, result.status)
                return False
        self._repo.append_message(session_id=live.chat_id, role="assistant", **message)
        self._note_engine_answer(live.chat_id)
        return True

    def _partial_snapshot(self, live: LiveSession, reason: str) -> dict[str, dict[str, Any]] | None:
        if not live.turn_in_flight and not live.turn_buffer:
            return None
        if live.turn_interrupted_notice_persisted:
            return None
        turn_id = self._interrupted_turn_id(live)
        if not turn_id:
            return None
        if live.pending_questions or live.pending_approvals:
            reason = "human_input_timeout"
            content = runner.turn_stopped_no_answer_message()
        else:
            content = "".join(f.get("text", "") for f in live.turn_buffer if f.get("type") == "token").strip()
        parts = build_message_parts(live.turn_buffer) if live.turn_buffer else None
        tool_calls: list[dict] = [{"interrupted": True, "reason": reason}]
        if parts:
            tool_calls.extend(parts_to_tool_calls(parts) or [])
        payload = {key: None for key in _ASSISTANT_MESSAGE_FIELDS}
        payload.update(content=content, tool_calls=tool_calls, parts=parts)
        return {turn_id: payload}

    async def _partial_save(self, live: LiveSession, *, reason: str, persist: bool = True) -> None:
        """Persist an interrupted turn so a torn-down session never dead-ends.

        #1973: a turn killed mid-flight used to be saved only when it had
        already emitted TEXT tokens — an answer interrupted while its first
        tool call was still running left the session with the user's question
        and nothing else, which is indistinguishable from "Agnes never
        replied" and is not recoverable by any later reload. A turn that was
        in flight now ALWAYS leaves a row: whatever text arrived (possibly
        empty), the ordered ``parts`` of the tool calls that did run, and the
        ``interrupted`` marker the web client renders as "this answer was
        interrupted".

        Keyed on ``turn_in_flight`` rather than on a non-empty
        ``turn_buffer``: a turn suspended on an approval, or one killed
        between delivery and its first frame, has an empty buffer and is
        exactly the case that used to vanish.

        A question or approval card still open when THIS teardown fires is a
        second case of the same bug (#2834 / TEAG-215): QuestionGate/
        ApprovalGate's own graceful timeout is what would normally end a
        turn like this durably (the ``error``-frame handler below), but
        ``live.handle.kill()`` a few lines after this call is about to
        cancel that very sleeper before it gets there — reachable because
        several of ``kill()``'s triggers (idle reap, an explicit session
        delete, ws-disconnect, server_shutdown) fire
        with no regard for a pending card. Detected here as
        ``live.pending_questions`` / ``live.pending_approvals`` still being
        non-empty — accurate at this exact point because it is read BEFORE
        ``live.handle.kill()`` runs — and routed through the SAME marker +
        copy (``runner.turn_stopped_no_answer_message()``) rather than the raw kill
        ``reason`` string ("idle_ttl", "ws_disconnect", ...), so the reload
        path renders the ONE explanation instead of the generic "this answer
        was interrupted" note, which names no next step.
        """
        self._interrupt_bound_turns(live, reason)
        if not live.turn_in_flight and not live.turn_buffer:
            return
        if live.turn_interrupted_notice_persisted:
            # The ``error``-frame handler already wrote this turn's
            # interrupted-notice row the instant the ``human_input_timeout``
            # frame landed (#2834 / TEAG-215) — this ``kill()`` just raced
            # that write rather than preceding it. Nothing new to persist;
            # still run the rest of this method's teardown (span close,
            # buffer clear, status publish) below.
            pass
        else:
            pending_human_timeout = bool(live.pending_questions) or bool(live.pending_approvals)
            if not persist:
                pass
            elif pending_human_timeout:
                await self._persist_interrupted_message(
                    live, reason="human_input_timeout", content=runner.turn_stopped_no_answer_message()
                )
            else:
                partial = "".join(f.get("text", "") for f in live.turn_buffer if f.get("type") == "token").strip()
                await self._persist_interrupted_message(live, reason=reason, content=partial)
        self._flush_pending_tool_audits(live)
        # This path clears `turn_in_flight` outside the pump, so it owes the
        # turn span its end too — an unended span is never exported at all.
        #
        # `session_ended`, not the `no_answer` a bare synthesized `done`
        # would imply: a teardown is not the agent failing, and an idle reap
        # or a capacity eviction must not put a red mark (and an owner's
        # attention badge) on every conversation it collects. The partial
        # answer this method just persisted is what the run points at.
        self._close_turn(live, {"type": "done"}, reason="session_ended")
        live.turn_buffer.clear()
        live.live_activity = None
        live.unpaired_approvals.clear()
        live.unpaired_timeout_actions.clear()
        live.turn_in_flight = False
        live.turn_interrupted_notice_persisted = False
        # A turn that died without a ``done`` never reaches the pump's status
        # publish, and the rail would keep a torn-down session pulsing
        # forever. The state is forced rather than derived: the pending cards
        # this session may still hold belong to a runner that is gone.
        self._publish_status(live, outcome="error", state="idle")

    async def _kill_locked(
        self,
        chat_id: str,
        *,
        reason: str,
        revoke_preview_tokens: bool = True,
        sandbox_destroyed: bool = False,
        refs_cleared: bool = False,
    ) -> None:
        if chat_id not in self._live:
            owner = await asyncio.to_thread(routing.owner_of, chat_id)
            if owner is not None and owner != routing.this_gateway_id():
                try:
                    await inbound.publish_control(chat_id, "kill", reason=reason)
                except inbound.InboundPublishFailed:
                    logger.warning(
                        "cross-gateway kill for %s could not be published (owner %s); "
                        "the owner's sandbox keeps running until its own reaper acts",
                        chat_id,
                        owner,
                    )
                try:
                    await asyncio.to_thread(self._repo.archive_session, chat_id)
                except Exception:
                    logger.exception("archive on cross-gateway kill failed for %s", chat_id)
                try:
                    await asyncio.to_thread(self._revoke_native_tickets, chat_id)
                except Exception:
                    logger.warning("broker ticket revocation failed for remote kill of %s", chat_id, exc_info=True)
                return
        session_to_retire = await asyncio.to_thread(self._repo.get_session, chat_id)
        fixed_retired = refs_cleared or _requires_verified_retirement(session_to_retire)
        if fixed_retired and not refs_cleared and not await self._retire_fixed_refs(session_to_retire):
            raise SessionRuntimeUnavailable("The conversation's previous executor could not be confirmed stopped")
        # Spawn-time profile is no longer needed once the session is torn down;
        # drop it so the map doesn't grow unboundedly with studio usage.
        self._session_profiles.pop(chat_id, None)
        self._session_profile_contexts.pop(chat_id, None)
        self._forget_profile(chat_id)
        self._session_preview_skills.pop(chat_id, None)
        self._known_protocol_sessions.discard(chat_id)
        self._revocation_checked.pop(chat_id, None)
        self._computer_notices.pop(chat_id, None)
        self._login_scrub_computers.pop(chat_id, None)
        # Revoke any broker tickets for this session so the rows don't linger
        # in the DB until TTL expiry (the raw values only ever lived in the
        # now-torn-down sandbox relay's memory, so this is hygiene, not a
        # security fix). Runs before the early-return so a not-live session
        # still gets its stale tickets cleared. (Devin review on #849.)
        try:
            if not fixed_retired:
                self._revoke_native_tickets(chat_id)
        except Exception:
            logger.warning("broker ticket revocation failed for %s on kill (non-fatal)", chat_id)
        # Wave 3C Q4 (spec §7): SessionEnd hard cap on any `data-app-preview:*`
        # grants minted during this chat — best-effort, alongside the ticket
        # revoke above. The 30-minute `expires_at` on the token itself is the
        # real backstop (a failure here just means the window stays open a
        # little longer, never a hang or an error surfaced to the caller).
        try:
            session_for_preview = self._repo.get_session(chat_id) if revoke_preview_tokens else None
            if session_for_preview is not None:
                from app.api.data_apps import revoke_preview_tokens_for_user
                from src.repositories import users_repo

                owner = users_repo().get_by_email(session_for_preview.user_email)
                if owner:
                    revoke_preview_tokens_for_user(owner["id"])
        except Exception:
            logger.warning("preview-token revocation failed for %s on kill (non-fatal)", chat_id)
        live = self._live.pop(chat_id, None)
        self.__dict__.get("_confined_step_chats", set()).discard(chat_id)
        self._drop_run_dispatch(chat_id)
        # The session is gone from `_live`, so nothing can schedule another
        # turn-end harvest for it; the `quiesce_harvests` flag has done its
        # job and is dropped rather than accumulating one entry per deleted
        # session for the process's lifetime.
        self._harvest_closed.discard(chat_id)
        if live is None:
            return
        self._retire_open_cards(live)
        await self._release_routing_lease(chat_id)
        live.state = SessionState.DEAD
        await self._partial_save(live, reason=reason)
        if live.handle is not None and not sandbox_destroyed and not fixed_retired:
            await live.handle.kill()
            if getattr(self._runtime_for_session(chat_id).provider, "sandbox_outlives_handle", False) is True:
                try:
                    await self._runtime_for_session(chat_id).provider.destroy(sandbox_id=live.handle.sandbox_id)
                except Exception:
                    logger.warning("kill: destroying sandbox %s failed", live.handle.sandbox_id, exc_info=True)
        for t in live.tasks:
            t.cancel()
        # wave-2F task 4: inbound_task lives outside `tasks` (see
        # LiveSession.inbound_task's docstring) precisely so it survives
        # every pause/respawn in between — teardown is the one place that
        # must stop it explicitly.
        if live.inbound_task is not None:
            live.inbound_task.cancel()
        if fixed_retired:
            pass
        elif self._durable.active(live):
            await self._durable.clear_refs(live)
        elif not live.fenced:
            self._repo.clear_sandbox_ref(chat_id)
        await self._durable.release_chat(chat_id)
        write_audit(
            user_email=live.user_email,
            action="chat.session_killed",
            details={"session_id": chat_id, "reason": reason},
        )
        from app.chat.session_export import PERMANENT_DELETE_KILL_REASON, export_chat_session_jsonl

        if reason == PERMANENT_DELETE_KILL_REASON:
            return
        try:
            export_chat_session_jsonl(chat_id)
        except Exception:
            logger.warning("chat session export failed for %s on kill (non-fatal)", chat_id, exc_info=True)

    # --- auto-title ---------------------------------------------------------

    def _maybe_start_auto_title(self, live: LiveSession) -> None:
        """Schedule a Haiku call to generate a session title if it
        doesn't have one yet. Idempotent per live session — sets
        ``auto_title_started`` before returning so the second trigger
        (the first ``assistant_message``, after the first user message
        already fired it) is a no-op.

        Best-effort: any failure is swallowed inside the task so the
        chat session never breaks because Haiku is down or
        ``ANTHROPIC_API_KEY`` is missing — the task falls back to a title
        cut from the user's own message instead. The task itself is
        appended to ``live.tasks`` so :meth:`kill` cancels it on shutdown.
        """
        if getattr(live, "channel_seat", False):
            live.auto_title_started = True
            return
        session = self._repo.get_session(live.chat_id)
        if session is None or session.title:
            # Either it already has a title (user-supplied at create
            # time, or a previous auto-title already landed and the
            # flag was reset by a respawn) or the session vanished.
            live.auto_title_started = True
            return
        # Schedule first, flag second: a create_task that raises (loop already
        # shutting down) must not leave the flag set with no task behind it.
        # The task cannot run before this method returns, so the order is safe.
        task = asyncio.create_task(self._run_auto_title(live))
        live.auto_title_started = True
        live.tasks.append(task)

    def _retry_auto_title_if_untitled(self, live: LiveSession) -> None:
        """Guarded ``_maybe_start_auto_title``: a scheduling failure (repo
        hiccup, loop shutting down) is logged, never raised into the caller
        — the WS pump and the resume path must not die for a cosmetic task —
        and leaves the session re-armed for the next trigger."""
        if live.auto_title_started:
            return
        try:
            self._maybe_start_auto_title(live)
        except Exception:
            live.auto_title_started = False
            logger.exception("auto-title scheduling failed for %s (non-fatal)", live.chat_id)

    async def announce_title(self, chat_id: str) -> bool:
        """Push the session's PERSISTED title as a ``session_renamed`` frame to
        every sink of its live session hosted in THIS process. Returns
        ``False`` (and does nothing) when the session is not live here or has
        no title. After a rename the initiating browser updates itself from
        the HTTP response; this is what keeps a second tab's
        sidebar current.

        Callers pass no title on purpose: the row is re-read under the
        session's ``_title_lock`` and broadcast before the lock is released, so
        two overlapping renames (or a rename racing the auto-title task) are
        announced in persistence order — the later announcement always reads
        the later value, and can never be overtaken by an older frame.

        Local-only by design: in a role-split deployment the sinks live on the
        owning gateway, and an api-role process has no LiveSession to reach.
        Best-effort — a dropped socket is handled inside ``_broadcast``.
        """
        live = self._live.get(chat_id)
        if live is None:
            return False
        async with live._title_lock:
            session = self._repo.get_session(chat_id)
            title = (session.title or "").strip() if session is not None else ""
            if not title:
                return False
            await self._broadcast(live, {"type": "session_renamed", "chat_id": chat_id, "title": title})
        return True

    async def _run_auto_title(self, live: LiveSession) -> None:
        """Task body: fetch the first user message, ask the model for a
        title — falling back to a cut of the message itself when the model
        path yields nothing — persist it, broadcast a ``session_renamed``
        frame.

        All errors are caught and logged — title generation is a
        cosmetic enhancement, not a load-bearing piece of the chat
        pipeline. Best-effort, but with a floor: when the model path yields
        nothing the fallback title is used, so a session with a message ends
        up titled unless persisting the title itself fails or the task is
        cancelled mid-flight (TCRD-290)."""
        from app.chat.artifact_selection import question_of
        from app.chat.auto_title import attachment_only_title, fallback_title, generate_title

        try:
            first_user = await asyncio.to_thread(self._repo.get_first_user_message, live.chat_id)
            if first_user:
                # A companion's first row starts with the server-composed
                # selection block (Ask Agnes): the title comes from the
                # reader's question behind it, not from the block.
                first_user = question_of(first_user)
            if not first_user:
                # Fired before any user_msg row was visible (shouldn't
                # happen — every trigger path persists first). Re-arm so
                # the next trigger for this session tries again instead of
                # leaving it untitled for the rest of its live span.
                live.auto_title_started = False
                return
            title: str | None = attachment_only_title(first_user)
            try:
                if title is None:
                    from app.chat.llm_main import live_config

                    llm_config = await asyncio.to_thread(live_config, self._config)
                    title = await generate_title(
                        first_user,
                        llm_auth=llm_config.llm_auth,
                        llm_provider=getattr(llm_config, "llm_provider", "anthropic"),
                        vertex=(
                            getattr(llm_config, "vertex_project_id", ""),
                            getattr(llm_config, "vertex_region", ""),
                        ),
                        session_id=live.chat_id,
                        follows_main=bool(getattr(llm_config, "follows_main", False)),
                    )
            except asyncio.CancelledError:
                # A pause or a kill cancels every task in ``live.tasks``, this
                # one included. Stop here — never fall through to the fallback
                # + persist below — but leave the session re-armed: a paused
                # session is resumed with the same LiveSession, and
                # ``_resume_live`` retries an untitled one right away instead
                # of waiting for a message the user may never send.
                # CancelledError is a BaseException so ``except Exception``
                # would not catch it anyway — this makes the intent explicit.
                live.auto_title_started = False
                raise
            except Exception:
                logger.exception(
                    "auto-title model call crashed for %s; falling back to the first message",
                    live.chat_id,
                )
            if not title:
                title = fallback_title(first_user)
                if title:
                    # DEBUG, not INFO: on a keyless instance this is every
                    # session, and the once-per-process WARNING in auto_title
                    # already carries the operator-facing signal.
                    logger.debug("auto-title: no usable model title for %s; using first-message fallback", live.chat_id)
            if not title:
                return
            # Conditional write: the user may have renamed the chat while we
            # were awaiting the model, and their name wins.
            if not await asyncio.to_thread(self._repo.set_title_if_unset, live.chat_id, title):
                logger.debug("auto-title: %s was titled meanwhile (user rename); keeping it", live.chat_id)
            # Either way, announce whatever is persisted NOW — ours, or the
            # user's — through the same ordered path the rename endpoint uses,
            # so the sidebar + thread header update without a refresh and a
            # co-driver never sees the model's title over the user's.
            # announce_title may raise if a socket dropped — swallow it; the
            # persisted title surfaces on the next sidebar load.
            try:
                await self.announce_title(live.chat_id)
            except Exception:
                logger.debug(
                    "auto-title: session_renamed broadcast failed for %s; title still persisted",
                    live.chat_id,
                )
        except asyncio.CancelledError:
            live.auto_title_started = False
            raise
        except Exception:
            logger.exception("auto-title task crashed for %s", live.chat_id)

    # --- session routing leases (wave-2F task 1, takeover in task 5) --------
    #
    # `chat:{chat_id}` on the coordination backend marks which gateway
    # replica currently hosts this session's LiveSession — claimed once per
    # entry into `self._live` (`_spawn_live` / `_resume_from_row` /
    # `_takeover_foreign_session`), renewed every reaper tick
    # (`_renew_routing_leases`, called from `_reap_once`), released on
    # teardown (`kill`). Claim/renew failures here (this method,
    # `_claim_routing_lease`) are still best-effort log-and-continue — this
    # narrow race (this gateway is ALREADY spawning/resuming the session
    # locally, e.g. two calls into `_spawn_live` racing for a brand new
    # chat_id, or a third gateway winning a simultaneous takeover) is left
    # as-is rather than retried, matching task 1's original posture. What
    # task 5 actually changed is what happens OUTSIDE this claim call: a WS
    # connect for a chat_id owned by a genuinely different gateway now goes
    # through `attach()` → `_takeover_foreign_session` (claim + destroy old
    # sandbox + fresh respawn) instead of racing a second runner into
    # existence locally, and a lease lost on the renew side tears the local
    # session down (`_renew_routing_leases` → `_teardown_lost_ownership`)
    # ONLY once a second, independent `owner_of` read positively confirms a
    # DIFFERENT concrete gateway now holds it (Critical-3 fix) — a bare
    # failed renew alone is ambiguous (genuine steal vs. a transient
    # coordination-backend blip) and no longer torn down on its own; see
    # `_renew_routing_leases`'s docstring. Under the default `memory`
    # backend this can never actually contend (single process, nothing else
    # holds the lease), so behavior there is unchanged from before routing
    # leases existed.

    async def _claim_routing_lease(self, chat_id: str) -> None:
        # asyncio.to_thread: routing.claim_session's coordination().lease_acquire
        # is a blocking Redis round-trip (WATCH/MULTI/EXEC) under the redis
        # backend — running it synchronously here would stall this replica's
        # entire event loop once per live session spawn. Same rationale as the
        # paused-sandbox-sweep lease acquire in _reap_once below.
        gateway_id = routing.this_gateway_id()
        claimed = await asyncio.to_thread(routing.claim_session, chat_id, gateway_id, ttl_s=_ROUTING_LEASE_TTL_SEC)
        if not claimed:
            owner = await asyncio.to_thread(routing.owner_of, chat_id)
            if owner == gateway_id:
                return
            logger.warning(
                "routing lease for %s not claimed (held by %s) — serving it locally anyway "
                "(narrow same-tick race; see the cross-gateway takeover path in attach()/"
                "_takeover_foreign_session for the general case, wave-2F task 5)",
                chat_id,
                owner,
            )

    async def _release_routing_lease(self, chat_id: str) -> None:
        # asyncio.to_thread: see _claim_routing_lease above.
        await asyncio.to_thread(routing.release_session, chat_id, routing.this_gateway_id())

    async def _renew_routing_leases(self) -> None:
        # asyncio.to_thread: see _claim_routing_lease above — this runs once
        # per non-DEAD live session on every ~60s reaper tick, so a blocking
        # renew per session under the redis backend would otherwise stall the
        # event loop repeatedly on every tick.
        await self._renew_bound_turns()
        await self._maintain_background_workers()
        await self._durable.purge_if_due()
        gateway_id = routing.this_gateway_id()
        for chat_id, live in list(self._live.items()):
            if live.state == SessionState.DEAD and not live.cancel_teardown_pending:
                continue
            await self._durable.renew(chat_id, live)
            renewed = await asyncio.to_thread(routing.renew_session, chat_id, gateway_id, ttl_s=_ROUTING_LEASE_TTL_SEC)
            if renewed:
                self._schedule_copilot_ticket_refresh(live)
                continue
            # Critical-3 fix: `renew_session` returning False is ambiguous by
            # design (see app.chat.routing's module docstring) — it collapses
            # "a DIFFERENT gateway genuinely stole this lease" and "the
            # coordination backend is unreachable right now" into the same
            # False. Tearing down on every False therefore used to turn an
            # ordinary transient Redis blip into a FLEET-WIDE outage: every
            # replica would independently decide it lost every session it
            # hosts on the very next reaper tick, even though nobody actually
            # took anything over. Disambiguate with a second, independent
            # read before acting: only a POSITIVE, concrete different holder
            # is proof of a genuine steal.
            owner = await asyncio.to_thread(routing.owner_of, chat_id)
            if owner is None or owner == gateway_id:
                # Not positively lost: either still unclaimed/expired with no
                # one else holding it, this gateway itself is somehow still
                # the holder (a transient renew hiccup), or owner_of's own
                # CoordinationUnavailable degrade (same None-on-outage
                # posture as renew_session) means we simply can't confirm
                # anything right now. In every one of these cases we do NOT
                # have proof of loss, so keep serving locally and let the
                # next ~60s reaper tick retry — a real outage self-heals the
                # moment the backend comes back, without ever having dropped
                # a single live session.
                logger.warning(
                    "routing lease renew for %s failed (owner_of=%s) but ownership is not "
                    "positively held by another gateway — likely a coordination-backend "
                    "blip; keeping the session live and retrying next reaper tick",
                    chat_id,
                    owner,
                )
                self._schedule_copilot_ticket_refresh(live)
                continue
            # wave-2F task 5: a lost renew PLUS a positively-different
            # concrete owner means another gateway's _takeover_foreign_session
            # already claimed this chat_id, destroyed our old sandbox, and
            # spawned its own fresh runner — this process must stop serving
            # it locally (_teardown_lost_ownership never touches the sandbox
            # or the repo's sandbox_ref again; the new owner already owns
            # both).
            logger.warning(
                "routing lease for %s lost to gateway %s — tearing down the local session "
                "(wave-2F task 5 cross-gateway takeover)",
                chat_id,
                owner,
            )
            await self._teardown_lost_ownership(chat_id, live)

    # --- idle reaper --------------------------------------------------------

    def start_idle_reaper(self) -> None:
        self._start_pending_dispatcher()
        if self._idle_task is None or self._idle_task.done():
            self._idle_task = asyncio.create_task(self._idle_reaper_loop())

    async def reap_orphan_sandboxes(self) -> int:
        """Destroy provider sandboxes that no live or persisted session owns.

        Only providers that manage host-local resources implement
        ``list_sandboxes`` (the docker provider lists containers by ownership
        label); for everyone else this is a no-op. The population this exists
        for is containers with NO surviving row — e.g. a session that was
        deleted, or refs a crashed gateway never persisted — which the
        paused-TTL sweep can never see (it walks rows, not containers).

        Three guards against reaping something legitimate:

        - a sandbox younger than ``_ORPHAN_SWEEP_MIN_AGE_SEC`` is skipped —
          ``_spawn_runner`` returns before ``set_sandbox_ref`` persists the
          reference, so a brand-new container legitimately has no row yet;
        - a chat this process is currently serving is skipped;
        - a sandbox whose session row still points at it is skipped — that is
          the resumable case, deliberately including a session that was ACTIVE
          when its gateway died: the next attach adopts the still-running
          container via ``_resume_from_row``. The accepted cost is that such a
          container lingers if its user never returns (it never pauses, so the
          paused-TTL sweep never sees it either); a stale-ref TTL is the known
          follow-up if that shows up in practice.

        Returns the number of sandboxes destroyed. Never raises.
        """
        lister = getattr(self._provider, "list_sandboxes", None)
        if not inspect.iscoroutinefunction(lister):
            return 0
        try:
            rows = await lister()
        except Exception:
            logger.debug("orphan sandbox sweep: provider listing failed", exc_info=True)
            return 0
        reaped = 0
        for row in rows or []:
            name = str(row.get("name") or "")
            if not name:
                continue
            chat_id = str(row.get("chat_id") or "")
            try:
                age = float(row.get("age_seconds") or 0.0)
            except (TypeError, ValueError):
                age = 0.0
            if age < _ORPHAN_SWEEP_MIN_AGE_SEC:
                continue
            if chat_id and chat_id in self._live:
                continue
            try:
                session = self._repo.get_session(chat_id) if chat_id else None
            except Exception:
                logger.debug("orphan sandbox sweep: row lookup failed for %s", chat_id, exc_info=True)
                continue
            referenced = session is not None and session.sandbox_id == name
            if referenced and row.get("metadata_guarded") is not False:
                continue
            destroy_exact = getattr(self._provider, "destroy_exact", None)
            container_id = str(row.get("container_id") or "")
            exact = inspect.iscoroutinefunction(destroy_exact) and bool(container_id)
            if referenced and not exact:
                continue
            try:
                if exact and destroy_exact is not None:
                    await destroy_exact(sandbox_id=name, container_id=container_id)
                else:
                    await self._provider.destroy(sandbox_id=name)
            except Exception:
                logger.debug("orphan sandbox sweep: destroy failed for %s", name, exc_info=True)
                continue
            reaped += 1
            logger.info(
                "orphan sandbox sweep: destroyed %s (chat_id=%r has no live or persisted owner)",
                name,
                chat_id,
            )
        return reaped

    async def _reclaim_paused_sandbox(self) -> bool:
        """Free one sandbox slot by destroying the least-recently-paused one.

        This is the paused-TTL sweep's teardown (destroy, clear the refs, drop
        the in-memory entry, release the routing lease) triggered by capacity
        pressure instead of by the clock. Everything it costs the evicted
        session is what that sweep would have cost it anyway at
        ``paused_ttl_seconds``: the transcript is untouched, only the parked
        sandbox goes, and the user's next message spawns a fresh one.

        Least-recently-paused first — the conversation nobody has come back to
        is the cheapest to take. A session this process is actively serving is
        never a candidate: its row can still carry a stale
        ``sandbox_paused_at`` between a resume and the write that clears it,
        so ``self._live`` is the authority on "in use", not the row.

        "In use" has to include *being brought back into use*.
        ``_resume_live`` holds ``live._resume_lock`` across
        ``provider.resume()`` + ``_install_runner`` — real I/O, seconds — and
        the session stays PAUSED with its ``sandbox_paused_at`` still set for
        that whole window, so the state check alone would happily destroy the
        sandbox of a conversation a user is actively bringing online (Devin
        Review on this PR). Taking the same lock is what makes this safe, and
        a candidate whose lock is already held is skipped rather than waited
        on: the spawning user should get the next-oldest slot now, not queue
        behind someone else's resume.

        Returns True when a slot was actually freed. Never raises.
        """
        async with self._reclaim_lock:
            return await self._reclaim_oldest_paused_sandbox()

    async def reclaim_paused_sandbox_before(self, deadline: float) -> bool:
        async with self._reclaim_lock:
            if time.monotonic() >= deadline:
                return False
            return await self._reclaim_oldest_paused_sandbox()

    async def _reclaim_oldest_paused_sandbox(self) -> bool:
        try:
            paused = self._repo.list_paused_sessions(paused_before=datetime.now(UTC))
        except Exception:
            logger.exception("capacity reclaim: listing paused sessions failed")
            return False
        current = self._current_runtime()
        candidates = [
            s
            for s in (paused or [])
            if s.sandbox_id
            and s.sandbox_paused_at is not None
            and not s.sandbox_id.startswith(COMPUTER_SANDBOX_PREFIX)
            and self._provider_for_reference(s.sandbox_id) is self._provider
            and not runtime_handoff.is_foreign_runtime_ref(s.sandbox_id, current=current)
        ]
        candidates.sort(key=lambda s: s.sandbox_paused_at)
        for session in candidates:
            live = self._live.get(session.id)
            if live is None:
                if await self._evict_paused_sandbox(session):
                    return True
                return False
            if live.state != SessionState.PAUSED or live._resume_lock.locked():
                continue
            async with live._resume_lock:
                # Re-check under the lock: a resume may have won the race for
                # it between the fast skip above and this acquire, in which
                # case the session is no longer ours to take.
                if live.state != SessionState.PAUSED or self._live.get(session.id) is not live:
                    continue
                if await self._evict_paused_sandbox(session):
                    return True
                return False
        return False

    async def release_allocated_sandbox(self, chat_id: str) -> bool:
        """Make sure NO sandbox is left allocated to `chat_id`.

        A routing lease marks an ACTIVELY ROUTED session; a paused one keeps
        its `sandbox_id` on the row with no lease at all, and teardown
        deliberately leaves those to the paused-TTL sweep — which walks
        ROWS. A permanent delete removes that row, so the sweep would never
        see the allocation again (Devin Review on #2529, round 20). This is
        the check that runs before the row goes.

        Returns True when nothing is allocated any more: no row, no
        `sandbox_id`, or one this call has just destroyed and cleared.
        Public (unlike `_evict_paused_sandbox`) because `app/api/chat.py`
        calls it as part of the permanent-delete precondition.
        """
        if getattr(self._runtime_for_session(chat_id).provider, "verifies_termination", None) is False:
            session = await asyncio.to_thread(self._repo.get_session, chat_id)
            if session is None or not getattr(session, "sandbox_id", None):
                return True
            if not await self._evict_paused_sandbox(session):
                return False
            after = await asyncio.to_thread(self._repo.get_session, chat_id)
            return after is None or not getattr(after, "sandbox_id", None)
        async with self._get_session_lock(chat_id):
            live = self._live.get(chat_id)
            async with live._resume_lock if live is not None else asyncio.Lock():
                session = await asyncio.to_thread(self._repo.get_session, chat_id)
                if session is None or not session.sandbox_id:
                    return True
                if _requires_verified_retirement(session):
                    if not await self._retire_fixed_refs(session):
                        return False
                    await self._kill_locked(
                        chat_id, reason="sandbox_release", sandbox_destroyed=True, refs_cleared=True
                    )
                    return True
                if live is not None:
                    live.state = SessionState.DEAD
                    self._cancel_linger(live)
                    if live.current_wait is not None:
                        live.current_wait.cancel()
                        await asyncio.gather(live.current_wait, return_exceptions=True)
                if await self._terminate_sandbox_verified(session.sandbox_id) is not True:
                    return False
                await self._kill_locked(chat_id, reason="sandbox_release", sandbox_destroyed=True)
                if live is None:
                    self._repo.clear_sandbox_ref(chat_id)
                after = await asyncio.to_thread(self._repo.get_session, chat_id)
                return after is None or not after.sandbox_id

    async def _evict_paused_sandbox(self, session) -> bool:
        """Destroy one paused sandbox and clear everything pointing at it.

        Split out of ``_reclaim_paused_sandbox`` only so the eviction itself
        reads the same whether or not the caller had a ``LiveSession`` lock to
        take. Returns True when the slot is genuinely free.
        """
        fixed = _requires_verified_retirement(session)
        previous_live = self._live.get(session.id)
        if fixed and not await self._retire_fixed_refs(session):
            return False
        try:
            if not fixed:
                await self._runtime_for_session(session).provider.destroy(sandbox_id=session.sandbox_id)
        except Exception:
            # Already gone is a success for our purposes — the slot is
            # free either way, and the refs below still need clearing.
            logger.debug("capacity reclaim: destroy failed for %s (already gone?)", session.sandbox_id)
        try:
            if not fixed:
                self._repo.clear_sandbox_ref(session.id)
        except Exception:
            # The container is gone but the row still points at it; leaving
            # the row would make the owner's next attach try to resume a
            # sandbox that no longer exists. Do not claim the slot.
            logger.exception("capacity reclaim: clearing sandbox ref failed for %s", session.id)
            return False
        if self._live.get(session.id) is previous_live:
            self._live.pop(session.id, None)
            self._drop_run_dispatch(session.id)
        try:
            await self._release_routing_lease(session.id)
        except Exception:
            logger.debug("capacity reclaim: routing lease release failed for %s", session.id)
        logger.info(
            "capacity reclaim: freed sandbox %s (session %s, paused since %s) to admit a new one",
            session.sandbox_id,
            session.id,
            session.sandbox_paused_at,
        )
        return True

    async def _spawn_with_capacity_reclaim(
        self, *, workdir, env, argv, sandbox_template: str | None = None, cli_wheel=None, step_network=None
    ) -> SandboxHandle:
        """``provider.spawn``, but a full host frees a parked slot and retries.

        A provider with a host-wide ceiling (the docker one) refuses to spawn
        once that many sandboxes exist, and paused sandboxes count against it
        while surviving until ``paused_ttl_seconds`` — 7 days by default. With
        a small ``docker_max_total_sandboxes`` those two defaults deadlock each
        other: a few parked conversations fill the host and every other user
        gets a failed attach for a week, with no path back short of an operator
        deleting containers by hand. Evicting the least-recently-paused sandbox
        is strictly better than refusing a live user, and costs the evicted
        session only what the TTL sweep would have cost it later anyway.

        Any other spawn failure propagates untouched — a broken spawn must not
        be answered by tearing down someone else's sandbox.
        """
        attempts = 0
        while True:
            try:
                # sandbox_template only when a profile set one, so a provider
                # (or a test double) that predates the keyword keeps its
                # exact old call shape.
                extra: dict[str, Any] = {"sandbox_template": sandbox_template} if sandbox_template else {}
                if cli_wheel is not None:
                    extra["cli_wheel"] = cli_wheel
                if step_network is not None:
                    if getattr(self._provider, "confines_step_network", False) is not True:
                        raise RuntimeError("this sandbox provider cannot confine a workflow step's network")
                    extra["step_network"] = step_network
                return await self._provider.spawn(workdir=workdir, env=env, argv=argv, **extra)
            except SandboxCapacityError:
                attempts += 1
                if attempts > _SPAWN_RECLAIM_MAX_ATTEMPTS or not await self._reclaim_paused_sandbox():
                    raise

    async def _idle_reaper_loop(self) -> None:
        # Startup reconciliation: containers a crashed predecessor left behind
        # are orphaned the moment this process starts, not 60 s later.
        try:
            await self.reap_orphan_sandboxes()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("startup orphan sandbox sweep failed; continuing")
        try:
            await self._pause_unowned_computer_sessions()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("startup unowned computer session sweep failed; continuing")
        while True:
            await asyncio.sleep(60)
            # #867: never let a single failed sweep kill the reaper task. Before
            # this guard, one unhandled error in _reap_once (a transient kill /
            # destroy / DB hiccup) propagated out of the loop and the reaper
            # died silently — after which paused/idle sandboxes accumulated
            # indefinitely (billable) with nothing reaping them. Log and carry
            # on to the next sweep instead.
            try:
                await self._reap_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("chat idle reaper sweep failed; continuing to next sweep")

    async def _end_headless_waiters(self, live: LiveSession) -> None:
        from app.chat.headless import HeadlessSink

        for entry in list(live.sinks):
            if isinstance(entry.sink, HeadlessSink):
                await entry.sink.close()

    async def _keep_repository_leases(self) -> None:
        live_ids = [
            chat_id
            for chat_id, live in list(self._live.items())
            if live.state in (SessionState.ACTIVE, SessionState.IDLE)
        ]
        try:
            await asyncio.to_thread(knowledge_repository_sandbox.keep_alive, live_ids)
        except Exception:
            logger.warning("reaper: keeping repository writer leases failed; they lapse at their TTL", exc_info=True)

    async def _reap_once(self) -> None:
        """One sweep of the reaper.

        For live sessions (ACTIVE/IDLE):
        - Idle longer than ``idle_ttl_seconds``: pause (on_detach='pause') or kill.
        - Active time (accumulated + current segment) exceeds ``max_session_seconds``:
          pause or kill. Active time only counts while ACTIVE — pause stops the clock.
        - Keepalive heartbeat: for ACTIVE sessions with sinks, extend the sandbox
          external timeout so it outlives the in-process reaper horizon.
        - Routing-lease heartbeat: renew every non-DEAD session's `chat:{chat_id}`
          routing lease (wave-2F task 1 — see app/chat/routing.py) so it survives
          the ~60s gap until the next tick.

        Paused-TTL sweep (repo rows, no live session required):
        - Sessions whose sandbox_paused_at is older than ``paused_ttl_seconds``
          have their sandbox destroyed and refs cleared.
        """
        idle_cutoff = self._config.idle_ttl_seconds
        max_active = self._config.max_session_seconds
        now = datetime.now(UTC)
        now_mono = time.monotonic()

        await self._renew_routing_leases()
        await self._sweep_channel_turns()
        await self._keep_repository_leases()

        to_pause: list[str] = []
        to_kill: list[tuple[str, str]] = []

        for chat_id, live in list(self._live.items()):
            if live.state == SessionState.DEAD and live.cancel_teardown_pending:
                if live.stop_teardown_pending and await self._durable.teardown_settled(live):
                    await self._finish_settled_stop_teardown(chat_id, live)
                continue
            if live.state == SessionState.DEAD:
                # 3x-crash respawn marks a session DEAD without popping it
                # from _live (only kill() pops). GC it here or dead entries
                # accumulate forever on long-running servers; kill() also
                # fires the partial-save and clears sandbox refs.
                to_kill.append((chat_id, "dead_gc"))
                continue
            if live.state not in (SessionState.ACTIVE, SessionState.IDLE):
                continue
            if live.sinks and now_mono - self._revocation_checked.get(chat_id, 0.0) >= 60.0:
                self._revocation_checked[chat_id] = now_mono
                await self._evict_if_main_revoked(chat_id)
            # Active-time cap: accumulator + current active segment.
            active_total = live.active_seconds_accum
            if live.state == SessionState.ACTIVE:
                active_total += now_mono - live.active_since
            over_cap_main_turn = (
                active_total > max_active
                and live.turn_in_flight
                and now_mono - live.turn_started_mono <= max_active
                and self._is_agent_thread_id(chat_id)
            )
            if over_cap_main_turn:
                self._mark_segment_due(chat_id)
            elif active_total > max_active:
                # Hard ceiling — ALWAYS kill, never pause, regardless of
                # on_detach. active_seconds_accum survives pause/resume by
                # design, so pausing here would re-trip on the next sweep
                # after every resume: an infinite pause/resume loop that
                # leaves the session permanently unusable but never freed.
                to_kill.append((chat_id, "max_session_seconds"))
                continue
            # Idle TTL: last_activity recency check.
            if (now - live.last_activity).total_seconds() > idle_cutoff:
                if self._config.on_detach != "pause":
                    # Same exemption as the pause branch below, extended to
                    # kill mode (#2834 / TEAG-215): idle_ttl_seconds and
                    # question_timeout_seconds share the same 1800s default
                    # (coincidence, not an enforced pairing), so an idle-TTL
                    # reap used to race a pending question/approval's own
                    # graceful timeout and routinely win — tearing the
                    # session down through kill() before QuestionGate/
                    # ApprovalGate ever got to run its own stop (which used
                    # to vanish silently; ``_partial_save`` below now renders
                    # it durably for the triggers that still reach a turn in
                    # flight). An in-flight turn — including one parked on a
                    # pending card — is left alone here and falls through to
                    # the keepalive sweep, same as the pause branch does.
                    if not live.turn_in_flight:
                        to_kill.append((chat_id, "idle_ttl"))
                        continue
                else:
                    # #1973: pausing mid-turn discards the in-flight answer —
                    # _pause_live cancels the pump, so the assistant_message
                    # that would have been persisted never arrives. The
                    # detach path (_linger_then_pause) has always waited for
                    # the turn to finish first; the reaper must agree, or a
                    # turn whose client disconnected loses its reply on the
                    # next sweep. The max_session_seconds ceiling above still
                    # ALWAYS kills, so a turn whose in-flight flag never
                    # clears cannot leak. An in-flight turn falls THROUGH to
                    # the keepalive below rather than skipping the sweep: it
                    # is the case that most needs the sandbox kept alive.
                    if not live.turn_in_flight:
                        to_pause.append(chat_id)
                        continue
            # Keepalive heartbeat for ACTIVE sessions with at least one sink —
            # or with a turn still running, which is the case a mid-answer
            # browser reload creates: no sink, but an answer being written that
            # must outlive the sandbox's external timeout (#1973).
            if live.state == SessionState.ACTIVE and (live.sinks or live.turn_in_flight) and live.handle is not None:
                try:
                    await self._runtime_for_session(live).provider.keepalive(
                        live.handle,
                        timeout_seconds=idle_cutoff + 300,
                    )
                except Exception:
                    logger.debug("keepalive failed for %s", chat_id)

        for chat_id in to_pause:
            live = self._live.get(chat_id)
            if live is not None:
                try:
                    await self._pause_live(live)
                except Exception:
                    logger.exception("reaper pause failed for %s — killing", chat_id)
                    await self.kill(chat_id, reason="reaper_pause_failed")

        for chat_id, reason in to_kill:
            # #867: per-item guard so one session that fails to kill doesn't
            # abort the rest of the sweep (and, with the loop guard above, can't
            # kill the reaper). Each sweep makes as much progress as it can.
            try:
                await self.kill(chat_id, reason=reason)
            except Exception:
                logger.exception("reaper kill failed for %s (%s); continuing", chat_id, reason)

        # Paused-TTL sweep: destroy sandboxes that have been paused too long.
        # Works purely from repo rows — catches pre-restart leftovers too.
        #
        # Cross-process singleton guard (wave-2C task 3): unlike the
        # idle/active reaping above (which only ever touches THIS replica's
        # in-memory `_live` sessions), this sweep reads the shared
        # `chat_sessions` table directly — every replica of a multi-replica
        # deployment would otherwise race to destroy the same paused
        # sandboxes on the same ~60s tick (harmless-but-wasteful duplicate
        # `destroy()` calls against the sandbox provider). A single
        # non-blocking `lease_acquire` per tick — not the full
        # acquire/renew/reacquire loop in app/coordination/leases.py's
        # `run_with_lease` — is the right granularity here: this work has
        # no long-lived "start"/"stop" state to bracket, just "did this
        # replica win this tick's coin flip". A replica that loses simply
        # tries again next tick (60s later — see `_idle_reaper_loop` — well
        # under any reasonable staleness tolerance for a TTL sweep).
        #
        # FLUSHALL story: the lease is only ever held for the duration of
        # one sweep (released in the `finally` below, or self-healing via
        # `_PAUSED_SWEEP_LEASE_TTL_SEC` if a replica dies mid-sweep) — there
        # is no persistent "held" state to lose if the coordination backend
        # loses its own state, so a backend outage just means every replica
        # skips (or every replica proceeds, under `memory` mode) until the
        # backend recovers; nothing to reacquire across a restart.
        try:
            # asyncio.to_thread: this runs on the same event loop as every
            # other request this replica serves, on a continuous ~60s tick
            # (see _idle_reaper_loop above) — a blocking Redis round-trip
            # here (real backend, not `memory`) must not stall unrelated
            # traffic while it waits on the socket.
            acquired_sweep_lease = await asyncio.to_thread(
                coordination().lease_acquire,
                _PAUSED_SWEEP_LEASE_NAME,
                default_holder_id(),
                ttl_s=_PAUSED_SWEEP_LEASE_TTL_SEC,
            )
        except CoordinationUnavailable:
            logger.warning("paused-sandbox sweep: coordination backend unavailable; skipping this tick")
            acquired_sweep_lease = False
        if acquired_sweep_lease:
            try:
                # Same lease, same tick: the orphan sweep also reads shared
                # state (the provider's own container list), so exactly one
                # replica should drive it per tick.
                try:
                    await self.reap_orphan_sandboxes()
                except Exception:
                    logger.exception("reaper: orphan sandbox sweep failed; continuing")
                ticks = self.__dict__.get("_unowned_session_sweep_ticks", 0) + 1
                self.__dict__["_unowned_session_sweep_ticks"] = ticks % _UNOWNED_SESSION_SWEEP_EVERY_TICKS
                if ticks == _UNOWNED_SESSION_SWEEP_EVERY_TICKS:
                    try:
                        await self._pause_unowned_computer_sessions()
                    except Exception:
                        logger.exception("reaper: unowned computer session sweep failed; continuing")
                paused_cutoff = now - timedelta(seconds=self._config.paused_ttl_seconds)
                # #867: a failing list_paused_sessions (DB hiccup) must skip
                # this cycle's sweep, not propagate out and kill the reaper.
                try:
                    paused_sessions = self._repo.list_paused_sessions(paused_before=paused_cutoff)
                except Exception:
                    logger.exception("reaper: list_paused_sessions failed; skipping paused sweep this cycle")
                    paused_sessions = []
                for session in paused_sessions:
                    # A session this process is bringing back online is not
                    # expired, whatever its row says: _resume_live holds
                    # `live._resume_lock` across provider.resume() +
                    # _install_runner while the session is still PAUSED with
                    # its stale sandbox_paused_at, so a tick landing inside
                    # that window would destroy the sandbox out from under the
                    # user. Same window the capacity reclaim closes with the
                    # same lock — rarer here (it needs a resume to coincide
                    # with the TTL expiring) but the same bug. It resumes; the
                    # next tick, 60s later, will find its timestamp cleared.
                    live = self._live.get(session.id)
                    if live is not None and live._resume_lock.locked():
                        continue
                    if self._foreign_runtime_ref(session) is not None:
                        continue
                    if _requires_verified_retirement(session):
                        previous_live = self._live.get(session.id)
                        if await self._retire_fixed_refs(session) and self._live.get(session.id) is previous_live:
                            self._live.pop(session.id, None)
                            self._drop_run_dispatch(session.id)
                        continue
                    # #867: guard the whole per-session teardown — a destroy
                    # failure was already tolerated, but a failing
                    # clear_sandbox_ref (DB hiccup) previously aborted the
                    # sweep. Each session makes as much progress as it can.
                    try:
                        try:
                            await self._runtime_for_session(session).provider.destroy(sandbox_id=session.sandbox_id)
                        except Exception:
                            logger.debug("destroy sandbox %s failed (already gone?)", session.sandbox_id)
                        self._repo.clear_sandbox_ref(session.id)
                        self._live.pop(session.id, None)
                        self._drop_run_dispatch(session.id)
                        try:
                            await self._release_routing_lease(session.id)
                        except Exception:
                            logger.debug(
                                "routing lease release failed for %s during paused-sandbox sweep",
                                session.id,
                            )
                    except Exception:
                        logger.exception("reaper: paused-TTL teardown failed for %s; continuing", session.id)
            finally:
                try:
                    await asyncio.to_thread(coordination().lease_release, _PAUSED_SWEEP_LEASE_NAME, default_holder_id())
                except CoordinationUnavailable:
                    pass
        else:
            logger.debug("paused-sandbox sweep: lease held elsewhere this tick; skipping")


# --- api-role thin producer (chat-manager-free forward path) ----------------
#
# A Slack webhook (or any load-balanced HTTP request) can land on a process
# that runs NO ChatManager at all: app/main.py only constructs one on
# Role.GATEWAY processes, so ``app.state.chat_manager`` is ``None`` on every
# api-role replica. Wave-2F final review F1: the Slack handlers there must
# still work as thin PRODUCERS — resolve/create the session row, enforce the
# same sender limits, persist the user message, and publish it to the
# ``chat-in:{chat_id}`` stream for whichever gateway owns (or later takes
# over) the session — without ever touching a ChatManager. An api replica is
# never an owner, so a producer ALWAYS forwards; it never attaches or
# spawns. These module-level functions are that path; ChatManager's own
# sibling methods delegate to them so the two can never drift.
#
# Reach/ownership disclosure: a producer can only ever HAND OFF. Delivery
# requires some gateway to own the session (its inbound consumer drains the
# stream); a brand-new session created by a webhook on an api replica has no
# owner until a gateway first attaches it, and the consumer's cursor seeding
# (F3 — see ``ChatManager._inbound_consumer_loop``) deliberately skips
# entries published before that first consumer start. The reference m-tier
# topology therefore routes ``/api/slack/*`` to gateway-role upstreams
# (deploy/caddy/Caddyfile.mtier; docs/DEPLOYMENT.md -> chat HA -> LB routing
# rule) — this producer path is the graceful-degradation fallback for
# webhooks that land on an api replica anyway, not the primary route.


record_daily_spend = ChatManager._record_daily_spend


def _to_micro_usd(usd: float) -> int:
    return max(0, math.ceil(round(usd * 1_000_000, 6)))


def turn_spend_usd(
    model: str | None,
    *,
    tokens_in: int | None,
    tokens_out: int | None,
    cache_read_tokens: int | None = None,
    cache_creation_tokens: int | None = None,
) -> float:
    return aggregate_cost_usd(
        model=model,
        input_tokens=int(tokens_in or 0),
        output_tokens=int(tokens_out or 0),
        cache_read_tokens=int(cache_read_tokens or 0),
        cache_creation_tokens=int(cache_creation_tokens or 0),
        external_rates=True,
    )


def call_spend_usd(model: str | None, usage: dict[str, int]) -> float:
    usd = call_cost_usd(
        model=model,
        input_tokens=usage["input_tokens"],
        output_tokens=usage["output_tokens"],
        cache_read_tokens=usage["cache_read_tokens"],
        cache_creation_tokens=usage["cache_creation_tokens"],
        external_rates=True,
    )
    return _to_micro_usd(usd) / 1_000_000


def frame_spend_usd(frame: dict) -> float:
    settled = frame.get("cost_usd") if frame.get("cost_complete") else None
    usd = (
        float(settled)
        if settled is not None
        else turn_spend_usd(
            frame.get("model"),
            tokens_in=frame.get("tokens_in"),
            tokens_out=frame.get("tokens_out"),
            cache_read_tokens=frame.get("cache_read_tokens"),
            cache_creation_tokens=frame.get("cache_creation_tokens"),
        )
    )
    return _to_micro_usd(usd) / 1_000_000


def daily_spend_usd(repo: ChatRepository, sender: str, *, strict: bool = False) -> float:
    key = ChatManager._daily_spend_key(sender)
    try:
        micro = coordination().incr(key, amount=0, ttl_s=_DAILY_SPEND_TTL_SEC)
    except CoordinationUnavailable:
        if strict:
            raise
        logger.warning(
            "daily spend cap check: coordination backend unavailable; treating %s as 0 spent today",
            sender,
        )
        return 0.0
    if micro == 0:
        micro = _db_spend_micro(repo, sender) if strict else _seed_daily_spend_from_db_if_needed(repo, sender, key)
    return micro / 1_000_000


def _db_spend_micro(repo: ChatRepository, user_email: str) -> int:
    return sum(
        _to_micro_usd(row["spend_usd"])
        + _to_micro_usd(
            turn_spend_usd(
                row["model"],
                tokens_in=row["tokens_in"],
                tokens_out=row["tokens_out"],
                cache_read_tokens=row["cache_read_tokens"],
                cache_creation_tokens=row["cache_creation_tokens"],
            )
        )
        for row in repo.daily_usage_by_model(user_email)
    )


def _seed_daily_spend_from_db_if_needed(repo: ChatRepository, user_email: str, key: str) -> int:
    date_bucket = datetime.now(UTC).strftime("%Y%m%d")
    seeded_marker_key = f"chat-spend-seeded:{user_email}:{date_bucket}"
    seed_lease_name = f"chat-spend-seed:{user_email}:{date_bucket}"
    try:
        if coordination().kv_get(seeded_marker_key) is not None:
            return 0
    except CoordinationUnavailable:
        return 0

    holder = default_holder_id()
    try:
        acquired = coordination().lease_acquire(seed_lease_name, holder, ttl_s=_DAILY_SPEND_SEED_LEASE_TTL_SEC)
    except CoordinationUnavailable:
        return 0
    if not acquired:
        return 0
    try:
        if coordination().kv_get(seeded_marker_key) is not None:
            return 0
        micro = _db_spend_micro(repo, user_email)
        seeded = coordination().incr(key, amount=micro, ttl_s=_DAILY_SPEND_TTL_SEC) if micro else 0
        coordination().kv_set(seeded_marker_key, "1", ttl_s=_DAILY_SPEND_TTL_SEC)
        return seeded
    except CoordinationUnavailable:
        return 0
    finally:
        try:
            coordination().lease_release(seed_lease_name, holder)
        except CoordinationUnavailable:
            pass


#: The ``RuntimeError`` reasons ``enforce_sender_limits`` raises — one per
#: guardrail the send gate enforces: the sender's daily spend, the
#: conversation's token budget, the sender's message rate. Every surface that
#: catches a refusal keys on these strings (the Slack bot's
#: ``_SENDER_LIMIT_MESSAGES``, the WebSocket reader loops in app/api/chat.py),
#: so they are named here rather than re-typed.
SENDER_LIMIT_REASONS = frozenset(
    {
        "daily_budget_exhausted",
        "max_session_tokens_exhausted",
        "rate_limit_exceeded",
        "companion_access_revoked",
        "message_too_long",
        "message_empty",
        "agent_access_revoked",
        "topic_closed",
    }
)
#: The ``kind`` of the ``error`` frame ``enforce_sender_limits`` broadcasts for
#: each of those refusals, in the same order. A sink that shares its delivery
#: channel with a handler that already explains the refusal (the Slack
#: slash command's ``EphemeralCommandSink``) uses this to post it once.
SENDER_LIMIT_FRAME_KINDS = frozenset(
    {"daily_budget", "max_session_tokens", "rate_limit", "companion_access", "message_too_long", "message_empty"}
)


def is_blank_message(text: str) -> bool:
    return not text.replace("\ufeff", "").strip()


def content_refusal(text: str) -> dict[str, Any] | None:
    from app.instance_config import chat_message_max_chars

    if is_blank_message(text):
        return {"type": "error", "kind": "message_empty", "message": "Type a message to send."}
    max_chars = chat_message_max_chars()
    if len(text) > max_chars:
        return {
            "type": "error",
            "kind": "message_too_long",
            "message": f"Message exceeds {max_chars:,} characters. Upload longer documents as files.",
            "max_chars": max_chars,
        }
    return None


class CompanionTurnRefused(RuntimeError):
    """``enforce_profile_access`` refused a companion turn. A ``RuntimeError``
    whose text is ``companion_access_revoked`` (a ``SENDER_LIMIT_REASONS``
    member) so every surface that already keys on those strings handles it;
    ``reason`` carries the validator's own word."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__("companion_access_revoked")


#: Copy for the ``companion_access`` refusal frame, by validator reason.
_COMPANION_REFUSAL_COPY = {
    "artifact_not_found": "You no longer have access to this artifact, so this conversation is closed.",
    "artifact_chat_disabled": "Ask Agnes is turned off for this artifact, so this conversation is closed.",
    "companion_pin_changed": (
        "The agent pinned to this artifact changed, so this conversation is closed. Open Ask Agnes again to continue."
    ),
    "companion_agent_gone": (
        "The agent pinned to this artifact was deleted, so this conversation is closed. "
        "Open Ask Agnes again to continue."
    ),
    "companion_version_unavailable": "The artifact version this conversation was about is no longer available.",
    "companion_persona_changed": (
        "The instructions for this artifact's chat changed — start a new conversation to continue."
    ),
    "companion_sender_mismatch": "Only the reader who opened this conversation can continue it.",
    "feature_disabled": "Workflows are turned off on this instance, so this conversation is closed.",
    "workflow_trashed": "This workflow is in the trash, so this conversation is closed.",
    "workflow_editor_required": "You no longer have edit access to this workflow, so this conversation is closed.",
}


def companion_refusal_message(reason: str) -> str:
    return _COMPANION_REFUSAL_COPY.get(reason, "This conversation is closed. Open Ask Agnes again to continue.")


def companion_refusal_frame(reason: str) -> dict[str, str]:
    return {
        "type": "error",
        "kind": "companion_access",
        "reason": reason,
        "message": companion_refusal_message(reason),
    }


def _turn_gated(live: Any) -> bool:
    return _artifact_bound(live) or getattr(live, "profile", None) == WORKFLOW_DESIGNER_SLUG


def _artifact_bound(live: Any) -> bool:
    """``live.artifact_bound``, strictly: only a real ``True`` binds, so a
    duck-typed live (a test double, a partially built stub) is never
    mistaken for an artifact-bound one."""
    return getattr(live, "artifact_bound", False) is True


def _user_id_or_email(user_email: str | None) -> str | None:
    """``users.id`` for an audit row, the email when unresolvable — the
    same fallback ``app.chat.audit.write_audit`` applies."""
    if not user_email:
        return None
    try:
        row = users_repo().get_by_email(user_email)
    except Exception:
        return user_email
    return row["id"] if row else user_email


async def enforce_profile_access(
    repo: ChatRepository,
    chat_id: str,
    sender: str,
    *,
    on_limit=None,
    stage: str = "turn",
) -> Any:
    """The per-turn access gate of a profiled session — today the
    ``artifact-companion`` (B5): the sender must be the session's owner and
    the persisted binding must still hold (``app.chat.artifact_companion.
    validate_session`` — reader access, the instance switch, the artifact's
    ``chat_enabled``, the pinned version, pin equality, the agent's
    liveness). No-op (``None``) for any other session; returns the
    ``CompanionResolution`` for a companion so the caller can compare the
    pin fingerprint.

    Module-level beside ``enforce_sender_limits`` for the same reason: the
    api-role thin producer (``produce_inbound_user_message``) has no
    ``ChatManager`` and must run the exact same gate. Repository and
    artifact reads run in ``asyncio.to_thread``. ``on_limit`` receives the
    ``error`` frame (``kind: companion_access``) before the refusal raises
    :class:`CompanionTurnRefused`. Every refusal is audited as
    ``chat.companion_denied`` (reason + stage, never content).
    """
    # The row itself is read on the loop — a primary-key lookup, exactly as
    # `produce_inbound_user_message` reads it two lines before calling here.
    # Only the validation (artifact, version, agent reads) goes off-loop.
    session = repo.get_session(chat_id)
    if is_designer_session(session):
        try:
            await asyncio.to_thread(check_designer_session, session, sender)
            return None
        except CompanionRefused as refused:
            reason = refused.reason
    elif not is_artifact_bound(session):
        return None
    elif sender != session.user_email:
        reason = "companion_sender_mismatch"
    else:
        try:
            return await asyncio.to_thread(validate_companion_session, session)
        except CompanionRefused as refused:
            reason = refused.reason
    log_safe(
        user_id=_user_id_or_email(session.user_email),
        action="chat.companion_denied",
        resource=f"session:{chat_id}",
        params={"reason": reason, "stage": stage},
    )
    if on_limit is not None:
        await on_limit(companion_refusal_frame(reason))
    raise CompanionTurnRefused(reason)


def session_token_budget_message(used: int, cap: int) -> str:
    """Copy for the ``max_session_tokens`` refusal frame.

    Names what was exhausted — a budget of tokens billed across every turn —
    and the next step, in words a reader who never heard of a context window
    can act on. It is Agnes's own guardrail, so it must not be worded (or,
    downstream, presented) as something the engine reported.
    """
    return (
        f"This conversation has reached its token budget ({used:,} of {cap:,} tokens billed "
        "across all its turns). Start a new conversation to continue, or ask an admin to "
        "raise chat.max_session_tokens."
    )


def record_cap_refusal(harness: str, sender: str, chat_id: str, cap: float, spent: float) -> None:
    if not use_pg():
        return
    try:
        chat_cap_refusals_repo().record(sender, chat_id, cap, spent, harness)
    except Exception:
        logger.warning("daily-cap refusal for chat %s was not recorded", chat_id, exc_info=True)


async def enforce_sender_limits(
    repo: ChatRepository,
    config: ChatConfig,
    sender: str,
    chat_id: str,
    *,
    text: str | None = None,
    on_limit=None,
    harness: str | None = None,
) -> None:
    """Sender-keyed daily-budget / per-session-token / rate-limit gate —
    the module-level implementation behind
    ``ChatManager._enforce_sender_limits`` (see that method's docstring).

    ``on_limit`` is an optional ``async (frame: dict) -> None`` callback
    invoked with the would-be error frame before the limit exception is
    raised — the ChatManager wrapper broadcasts it to the local sinks; the
    api-role thin producer passes nothing (no local socket to put it on).
    The raised ``RuntimeError`` reasons are unchanged either way.
    """
    refusal = content_refusal(text) if text is not None else None
    if refusal is not None:
        if on_limit is not None:
            await on_limit(refusal)
        raise RuntimeError(refusal["kind"])
    spend_cap = daily_spend_cap_for(config, sender)
    if spend_cap > 0:
        from app.chat.config import daily_topup_usd

        spend_cap += await asyncio.to_thread(daily_topup_usd, sender)
        spent_usd = daily_spend_usd(repo, sender)
        if spent_usd >= spend_cap:
            recorded = asyncio.create_task(
                asyncio.to_thread(record_cap_refusal, harness or config.harness, sender, chat_id, spend_cap, spent_usd)
            )
            if on_limit is not None:
                await on_limit(
                    {
                        "type": "error",
                        "kind": "daily_budget",
                        "message": f"Daily spend cap of ${spend_cap:.2f} reached. Try again tomorrow.",
                    }
                )
            await recorded
            raise RuntimeError("daily_budget_exhausted")
    # Per-conversation token budget — the CUMULATIVE tokens billed over the
    # whole conversation (chat_messages tokens_in + tokens_out + cache
    # writes, summed on every send; the session row itself is never UPDATEd
    # — DuckDB 1.5.3 FK+index bug documented in persistence.py). This is not
    # the context window: compaction bounds what the engine re-sends per
    # call, and nothing but this knob bounds the sum, so the refusal must
    # say "budget", never read as a context overflow the engine should have
    # compacted away (TCRD-291). ``0`` disables the cap.
    if config.max_session_tokens > 0:
        session_tokens = repo.session_total_tokens(chat_id)
        if session_tokens >= config.max_session_tokens:
            segment = repo.get_session(chat_id)
            if segment is not None and segment.agent_thread in ("main", "topic"):
                session_tokens -= segment.thread_segment_token_base
        if session_tokens >= config.max_session_tokens:
            if on_limit is not None:
                await on_limit(
                    {
                        "type": "error",
                        "kind": "max_session_tokens",
                        "message": session_token_budget_message(session_tokens, config.max_session_tokens),
                    }
                )
            raise RuntimeError("max_session_tokens_exhausted")
    # Per-user message-rate cap keyed on the SENDER (SR-10), enforced via
    # a coordination-backend fixed-window counter (see _msg_window_key) —
    # atomic incr-then-compare: this attempt is unconditionally counted
    # (matches how most fixed-window API rate limiters behave — an
    # attempt made while already over the cap still consumes a slot in
    # the window rather than being a free retry) and only rejected if
    # the count including it exceeds the configured cap.
    try:
        attempt_count = coordination().incr(ChatManager._msg_window_key(sender), ttl_s=_MSG_WINDOW_TTL_SEC)
    except CoordinationUnavailable:
        logger.warning("message-rate check: coordination backend unavailable; allowing message for %s", sender)
        attempt_count = 0
    if attempt_count > config.rate_messages_per_hour:
        if on_limit is not None:
            await on_limit(
                {
                    "type": "error",
                    "kind": "rate_limit",
                    "message": (
                        f"Rate limit hit: {config.rate_messages_per_hour} messages/hour. Slow down or wait an hour."
                    ),
                }
            )
        raise RuntimeError("rate_limit_exceeded")


async def refuse_revoked_main_conversation(repo: Any, chat_id: str) -> None:
    from app.chat.agent_conversations import (
        AGENT_ACCESS_REVOKED,
        TOPIC_CLOSED_CODE,
        is_agent_thread,
        main_conversation_runnable,
        topic_closed,
    )

    session = await asyncio.to_thread(repo.get_session, chat_id)
    if is_agent_thread(session) and not await asyncio.to_thread(main_conversation_runnable, session):
        raise RuntimeError(AGENT_ACCESS_REVOKED)
    if topic_closed(session):
        raise RuntimeError(TOPIC_CLOSED_CODE)


def emit_chat_message_event(*, chat_id: str, surface: str, sender: str) -> None:
    """Emit one ``chat.message`` usage event per user chat turn — the
    module-level implementation behind ``ChatManager._emit_chat_message_event``
    (see that method's docstring). Best-effort by contract: telemetry must
    never block or fail a send."""
    try:
        user_id: str | None = None
        try:
            row = users_repo().get_by_email(sender)
            user_id = (row or {}).get("id")
        except Exception:
            # Identity resolution is best-effort; username still keys the event.
            pass
        usage_repo().emit_server_event(
            event_type="chat.message",
            user_id=user_id,
            username=sender,
            props={"surface": surface, "session_id": chat_id},
        )
    except Exception:
        logger.warning("usage_events emit failed for chat.message (session %s)", chat_id)


def _record_message_sent(
    chat_id: str, surface: Any, sender: str, message_id: Any, chars: int, turn_id: str | None
) -> None:
    if message_id is None:
        return
    surface_name = str(getattr(surface, "value", surface) or "")
    product_events.record(
        "chat.message_sent",
        actor=sender,
        object_id=chat_id,
        client_kind=client_kind_for_surface(surface_name),
        source_ref=("chat_message", str(message_id)),
        attrs={"chat_surface": surface_name, "chars": chars, "turn_id": turn_id},
    )


def _unarchive_after_user_message(repo: ChatRepository, chat_id: str) -> None:
    """A conversation that just received a question belongs in its owner's
    history — un-archive it if something archived it out from under them.

    The empty-session GC decides "no messages" for an instant and can lose the
    race with the message about to arrive (``ChatManager.create_session``
    protects every session it can SEE as open; a row created a moment ago that
    has not attached yet is the window that leaves). The result was permanent:
    an archived session with real turns is in no list and nothing un-archives
    a row, so the conversation grew in the transcript store while its owner
    could not find it. Best-effort by design — the message is already
    persisted and a failure here must never cost the turn — and logged at
    WARNING when it actually fires, because that is the race still happening
    and we want to hear about it.

    It does not ask WHO archived the row, and the honest reading of that is:
    a conversation you are still sending messages to belongs in your list.
    Archiving kills the sandbox and drops the session from the live registry,
    so a user message can only reach an explicitly archived conversation from
    a tab still open on it (which re-attaches and resumes) or from a message
    already past its claim gate when the archive landed — in both cases the
    person is demonstrably still in that conversation, and the alternative is
    the defect above: it keeps growing where they cannot see it. Re-archiving
    is one click; a conversation lost to the rail was not recoverable at all.
    An earlier version of this docstring claimed a deliberate archive could
    never be reversed here, which was simply false (Devin review on this PR).
    """
    try:
        if repo.restore_session_if_archived(chat_id):
            logger.warning(
                "session %s was archived but received a user message — restored it to the owner's history",
                chat_id,
            )
    except Exception:
        logger.exception("could not check/restore the archived state of %s", chat_id)


def foreign_lease_session_ids(repo: ChatRepository, user_email: str, *, skip_chat_ids=()) -> set[str]:
    """``user_email``'s sessions whose ``chat:{id}`` routing lease is
    positively held by a DIFFERENT gateway than this process — i.e. the ones
    that are live somewhere we cannot see from here.

    The cross-replica half of the per-user concurrency cap (spec §3.2), and
    also what the empty-session GC must not archive: a conversation open in
    another gateway's session is somebody's conversation, not an orphan.
    Both callers share this one predicate so "live elsewhere" is decided in a
    single place — :func:`count_foreign_lease_sessions` is a thin count over
    it.

    ``skip_chat_ids``: chat_ids already governed by the caller's own local
    predicate (``ChatManager._active_count_for_user`` passes its ``_live``
    registry). An api-role producer passes nothing — it hosts no live
    sessions, and its own gateway id never holds a chat lease, so every
    positively-owned session of the user counts.

    May raise on repo/enumeration errors — ``routing.owner_of`` itself
    already degrades to ``None`` on ``CoordinationUnavailable`` (each
    candidate is then simply not reported), and callers wrap the whole call
    in their own fail-open handling.
    """
    out: set[str] = set()
    this_gw = routing.this_gateway_id()
    # include_profiled: this enumerates SESSIONS, not history. A builder
    # conversation held by another gateway is as live as any other and must
    # count here, or its turns route to a gateway that is not holding it.
    candidates = {s.id for s in repo.list_sessions(user_email, include_profiled=True)}
    for chat_id in candidates:
        if chat_id in skip_chat_ids:
            continue  # already governed by the caller's local predicate
        owner = routing.owner_of(chat_id)
        if owner is not None and owner != this_gw:
            out.add(chat_id)
    return out


def count_foreign_lease_sessions(repo: ChatRepository, user_email: str, *, skip_chat_ids=()) -> int:
    """How many of ``user_email``'s sessions on another gateway are doing
    something — what the cap check (and the Slack ``/status`` command) read.

    Narrows :func:`foreign_lease_session_ids`'s raw "live somewhere else" set
    with :func:`session_counts_toward_cap`, exactly like
    ``ChatManager._active_count_for_user`` narrows its own local-plus-foreign
    set — this process has no local live registry to pass, so every
    candidate takes the foreign (status-snapshot) branch (TEAG-214 / #2833).
    """
    ids = foreign_lease_session_ids(repo, user_email, skip_chat_ids=skip_chat_ids)
    return sum(1 for chat_id in ids if session_counts_toward_cap(chat_id, None))


async def enforce_concurrency_cap_on_resume(
    repo: ChatRepository, config: ChatConfig, sender: str, chat_id: str
) -> None:
    """Thin-producer twin of ``ChatManager._enforce_concurrency_cap_on_resume``,
    for processes with no local ``ChatManager`` — Devin review follow-up on
    #2862 ("Forwarded messages bypass conversation cap"): the manager's own
    gate only ever ran on the gateway that OWNS the session. A message for an
    idle session hosted elsewhere takes ``send_user_message``'s early forward
    branch straight to :func:`produce_inbound_user_message`, which used to
    persist and publish it with no cap check at all, and the owning gateway's
    ``_inbound_consumer_loop`` delivers a forwarded message via
    ``_deliver_local_user_message`` directly, bypassing ``send_user_message``
    entirely. Checking HERE, before persist, is what makes a forwarded send
    obey the same limit as a direct one — same placement as
    ``enforce_sender_limits`` immediately above it in this file, and the
    same producer-side pattern :func:`resolve_or_create_slack_session` already
    uses for the create-time cap.

    No local ``_live`` registry exists in this process, so every session of
    ``sender``'s takes the foreign (status-snapshot) branch of
    ``session_counts_toward_cap``, exactly like :func:`count_foreign_lease_sessions`.

    **Known gap** (same posture as that function's other cross-gateway
    callers, and named explicitly in the review this closes): this process
    has no per-user lock to hold across this check and the eventual
    ``turn_in_flight`` transition on the OWNING gateway — unlike
    ``ChatManager._enforce_concurrency_cap_on_resume``'s in-process
    reservation (``_resuming_chat_ids`` / ``_get_cap_lock``), which only
    protects sends handled by the SAME process. Two concurrent forwarded
    resumes for the same user, landing on different processes at the same
    instant, can still both pass this check. Closing that fully needs
    cross-process coordination (a shared reservation in the coordination
    backend), not a process-local lock — worth doing if forwarding becomes
    more than the Slack-only edge case it is today (see
    ``ChatManager.send_user_message``'s "Ordering disclosure" docstring
    section).
    """
    if session_counts_toward_cap(chat_id, None):
        return
    try:
        active = count_foreign_lease_sessions(repo, sender)
    except Exception:
        # Same fail-open-to-serving posture as resolve_or_create_slack_session.
        logger.warning("producer-side cap-on-resume check for %s failed — allowing the resume", sender, exc_info=True)
        return
    cap = concurrency_cap_for(config, sender)
    if active >= cap:
        raise ConcurrencyCapHit(f"user {sender} has {active} active sessions; cap = {cap}", active=active, cap=cap)


def resolve_or_create_slack_session(
    repo: ChatRepository,
    config: ChatConfig,
    *,
    user_email: str,
    surface: Surface,
    slack_channel_id: str | None,
    slack_thread_ts: str | None = None,
    agent_id: str | None = None,
) -> ChatSession:
    """Producer-side counterpart of ``ChatManager.create_session`` for the
    Slack surfaces, for processes with NO ChatManager (api role).

    De-dupes FIRST (an existing DM/thread session must always be
    forwardable — returning it can never add to the cap), then enforces the
    per-user concurrency cap via the lease-derived count (this process
    hosts no live sessions, so the foreign-lease count IS the whole count),
    then creates the row. Raises ``ConcurrencyCapHit`` / ``RuntimeError``
    with the same semantics as ``create_session``.
    """
    if agent_id:
        from src.voice.instructions import assert_email_may_use

        assert_email_may_use(user_email, agent_id)
    if not config.enabled:
        raise RuntimeError("chat.enabled is false")
    if surface == Surface.SLACK_DM and slack_channel_id:
        existing = repo.get_slack_dm_session(slack_channel_id)
        if existing is not None:
            return existing
    if surface == Surface.SLACK_THREAD and slack_channel_id and slack_thread_ts:
        existing = repo.get_slack_thread_session(slack_channel_id, slack_thread_ts, user_email)
        if existing is not None:
            return existing
    try:
        active = count_foreign_lease_sessions(repo, user_email)
    except Exception:
        # Same fail-open-to-serving posture as _active_count_for_user.
        logger.warning("producer-side session count for %s failed — allowing create", user_email, exc_info=True)
        active = 0
    cap = concurrency_cap_for(config, user_email)
    if active >= cap:
        raise ConcurrencyCapHit(
            f"user {user_email} has {active} active sessions; cap = {cap}",
            active=active,
            cap=cap,
            # No ids: this path counts leases (count_foreign_lease_sessions)
            # without enumerating them, and the Slack surfaces it serves have
            # no conversation list to name them into anyway.
        )
    return repo.create_session(
        user_email=user_email,
        surface=surface,
        slack_channel_id=slack_channel_id,
        slack_thread_ts=slack_thread_ts,
        title=None,
        agent_id=agent_id,
        # uuid-shaped on engine instances — see engine_session_id. Without
        # this the producer path minted chat_<hex> rows that the engine
        # provider can never spawn, and the Slack de-dupe pinned the DM to
        # that dead row forever.
        session_id=engine_session_id(config),
        origin=_default_origin_for_surface(surface, agent_id),
    )


async def produce_inbound_user_message(
    repo: ChatRepository,
    config: ChatConfig,
    chat_id: str,
    text: str,
    *,
    sender_email: str | None = None,
    slack_origin: dict | None = None,
    client_msg_id: str | None = None,
    response_format: dict | None = None,
    reply_origin: dict | None = None,
) -> None:
    """Thin-producer forward: enforce limits, persist the user message, emit
    telemetry, and publish to the ``chat-in:{chat_id}`` stream — the
    module-level implementation behind
    ``ChatManager._forward_inbound_message`` (see that method's docstring
    for the raise contract), callable from processes with no ChatManager.

    ``client_msg_id`` (#1973) goes through the SAME atomic claim as the
    direct-owner path, which is what makes the guard hold across a role-split
    deployment: this function is the persist for a message that arrived on a
    replica which does not host the session, so a claim made only in the
    manager's process-local set would not have covered it.

    Minted HERE, before the user row is persisted -- same placement and
    reasoning as ``ChatManager.send_user_message``'s ``turn_id`` (see that
    method's comment): this is the thin-producer's own persist of the user
    row, so it is the only place on THIS path that can mint before persist.
    It rides the published ``chat-in:{chat_id}`` entry so the owning
    gateway's ``_inbound_consumer_loop`` can hand the SAME id to
    ``_deliver_local_user_message`` instead of minting a fresh one there --
    closing the gap where a forwarded turn's user row and assistant row used
    to disagree on their turn_id.
    """
    session = repo.get_session(chat_id)
    if session is None:
        raise SessionNotFound(chat_id)
    if client_msg_id and repo.get_message_by_client_msg_id(chat_id, client_msg_id) is not None:
        logger.info(
            "dropping duplicate inbound user_msg for %s (client_msg_id=%s already persisted)",
            chat_id,
            client_msg_id,
        )
        return
    from src.computers import config as computers_config

    if not computers_config.enabled() and str(session.sandbox_id or "").startswith(COMPUTER_SANDBOX_PREFIX):
        raise SessionComputersDisabled(chat_id)

    sender = sender_email or session.user_email
    await refuse_revoked_main_conversation(repo, chat_id)
    await enforce_sender_limits(repo, config, sender, chat_id, text=text)
    # TEAG-214 Devin finding ("Forwarded messages bypass conversation cap"):
    # this is the one persist point every forwarded/producer-side send shares
    # (a cross-gateway forward from send_user_message, or an api-role replica
    # with no ChatManager at all) — see enforce_concurrency_cap_on_resume's
    # docstring for the known cross-process race this does not fully close.
    await enforce_concurrency_cap_on_resume(repo, config, sender, chat_id)
    # B5a on the role-split ingress too: a forwarded companion turn is
    # refused before it is persisted, exactly as the direct path refuses it.
    await enforce_profile_access(repo, chat_id, sender, stage="turn")
    await agent_job_turns.refuse_if_job_session_busy(chat_id, None)
    if not await claim_user_message(chat_id, client_msg_id):
        # Same rule as the local path: only an existing row is a duplicate;
        # a claim held by a producer still mid-insert is waited out.
        existing = repo.get_message_by_client_msg_id(chat_id, client_msg_id) if client_msg_id else None
        if existing is None:
            raise UserMessageClaimBusy(chat_id, client_msg_id)
        logger.info(
            "dropping duplicate inbound user_msg for %s (client_msg_id=%s already persisted as %s)",
            chat_id,
            client_msg_id,
            existing.id,
        )
        return
    turn_id = str(uuid4())
    try:
        # #2365 review: the returned row used to be discarded here, so a
        # forwarded turn's message id never reached the chat-in entry below
        # (unlike the direct-owner path's send_user_message, which already
        # threads its own persisted row's id through _deliver_local_user_
        # message) -- a memory written during that turn could record
        # source_turn_id but never source_message_id.
        with _fenced_by_agent(getattr(session, "agent_id", None)):
            user_message = repo.append_message(
                session_id=chat_id,
                role="user",
                content=text,
                sender_email=sender,
                turn_id=turn_id,
                client_msg_id=client_msg_id,
            )
        # Same milestone, the forwarded half of the same ingress — see the note
        # on the direct-owner path above. Both persists, or a role-split
        # deployment records the step only when the session happens to be
        # hosted in the process the message arrived at.
        mark_journey_by_email(sender, first_asked=True)
    except DuplicateClientMessage:
        # Same as the local path: the row exists (the claim had forgotten
        # it), so nothing is published and the caller acknowledges a
        # duplicate.
        logger.info(
            "dropping duplicate forwarded user_msg for %s (client_msg_id=%s already persisted)",
            chat_id,
            client_msg_id,
        )
        return None
    except Exception:
        await release_user_message_claim(chat_id, client_msg_id)
        raise
    # Unconditional, NOT keyed on the `session` row fetched at the top of this
    # function: the GC can archive the row during the limit checks, the claim
    # and the append that happen in between, and that stale `archived=False`
    # would skip the restore and recreate the vanished-conversation defect on
    # exactly the forwarded / role-split delivery this path serves (Devin
    # review on this PR). `restore_session_if_archived` reads before it writes,
    # so the normal case costs one indexed lookup and no write.
    message_id = getattr(user_message, "id", None)
    # From here on the row EXISTS: a failed publish (or audit write) must
    # reach the caller as persisted-but-undelivered, never as a plain
    # failure a client would answer by resending — the resend is a new
    # client_msg_id and a second copy of the row (review on #2701).
    try:
        _unarchive_after_user_message(repo, chat_id)
        # F2d (audit-full-coverage plan, Task 6): the thin-producer twin of
        # ChatManager.send_user_message's ingress write below — an api-role
        # replica with no local ChatManager (or a cross-gateway forward) reaches
        # here instead, never both for the same message.
        write_audit(
            user_email=sender,
            action="chat.user_message",
            details={"session_id": chat_id, "chars": len(text)},
        )
        _record_message_sent(chat_id, session.surface, sender, message_id, len(text), turn_id)
        emit_chat_message_event(
            chat_id=chat_id,
            surface=getattr(session.surface, "value", str(session.surface)),
            sender=sender,
        )
        await inbound.publish_inbound(
            chat_id,
            text,
            slack=slack_origin,
            reply_origin=reply_origin,
            turn_id=turn_id,
            message_id=message_id,
            **({"client_msg_id": client_msg_id} if client_msg_id is not None else {}),
            # The owning gateway cannot recover this: `live.user_email` there is
            # the session's owner, not whoever typed on this replica.
            sender=sender,
            **({"response_format": response_format} if response_format is not None else {}),
        )
    except inbound.InboundPublishFailed as e:
        # Callers (the Slack bot) catch this type specifically, so it keeps
        # its identity; the marks let the WS route tell "the row exists"
        # from a failure before the persist.
        e.persisted_message_id = message_id  # type: ignore[attr-defined]
        e.client_msg_id = client_msg_id  # type: ignore[attr-defined]
        raise
    except Exception as e:
        raise UserMessagePersistedButUndelivered(message_id, client_msg_id) from e
    return message_id
