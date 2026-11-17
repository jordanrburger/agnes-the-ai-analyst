"""KaiEngineProvider — run web-chat sessions on the embedded kai-agent turn engine.

A ``SandboxProvider`` (``chat.provider: kai-agent``), next to ``docker``
and ``docker`` — except the "sandbox" it provides is the embedded `kai-agent`
turn engine this instance already hosts for ``app/api/kai.py``. The engine
owns its own agent loop, its own conversation store and its own remote
execution sandbox, so unlike the sibling providers nothing is spawned here:
``spawn()`` returns an in-process handle that speaks the runner's stdio frame
protocol on one side and the engine's HTTP surface on the other.

Why a provider and not a new transport: the frame protocol is the currency of
the whole chat stack — the manager persists, replays, meters and fans out
*frames*, and the web client renders them over the existing WebSocket. A
handle that translates the engine's SSE stream into those frames gets every
existing behavior (history, mid-turn reconnect replay, sinks, auto-title,
message-rate limits) without touching the manager or a line of frontend code.
``app/chat/harness.py`` documents the same decoupling for in-sandbox engines;
this module is the shape it takes for an engine that replaces the sandbox as
well as the loop.

The translation, per turn (``user_msg`` stdin frame → one ``POST /api/chat``):

    engine SSE event (AI-SDK UI stream)      runner frame
    ---------------------------------------  ---------------------------------
    (turn accepted, before the POST)         activity {kind: starting}
    start                                    activity {kind: thinking}
    text-delta {delta}                       token {text}
    tool-input-start {toolCallId, toolName}  activity {kind: tool_input, tool, tool_use_id}
    tool-input-available {toolCallId, ...}   tool_call {tool_use_id, tool, args}
    tool-approval-request {toolCallId}       approval_request {request_id, ...}
      ... for AskUserQuestion                question_request {questions, ...}
    tool-output-available {toolCallId, out}  tool_result {tool_use_id, result}
    tool-output-error {toolCallId, errText}  tool_result {tool_use_id, result}
    error {errorText}                        error {kind: engine_error}
    finish / stream end                      assistant_message + done

``cancel`` maps to ``POST /api/chat/{id}/stop``; ``approval_decision`` and
``question_answer`` both map to ``POST /api/chat/{id}/approval`` — on this
engine the approval channel is also the answer channel (see
``_raise_question``). The stop is not only the user's Stop: the
engine's notion of an in-flight message must never outlive this handle's, so
every involuntary end of a turn (SSE read timeout, mid-stream failure, the
teardown behind ``pause`` and crash-respawn) stops it upstream too. A turn
orphaned anyway — by a process that died without running teardown at all —
surfaces as a ``409`` on the next message, which the handle clears and retries
once rather than passing on (the handle advertises
``supportsApprovalRequestedEvent`` so the engine raises approvals as events
instead of parking them on a UI heuristic; with ``chat.approvals_enabled``
off, the handle auto-denies each request — the same instant-deny the native
gate applies). ``allow_session`` is honoured HERE, not by the engine: its
approval endpoint knows only allow/deny per call, so the handle remembers the
approved call — tool plus arguments, the native gate's ``_session_approved``
key — and answers the engine's next request for that identical call itself,
with no card, recording the remembered decision on that call's tool line
(issue #2161). ``ticket_push`` frames are dropped: the engine authenticates
with the session JWT this module mints through
``app.api.kai.mint_engine_session_token`` — the same claims contract
``POST /api/kai/sessions`` serves to external consumers — and its sandbox
egress rides the per-turn tickets the engine itself mints at
``/api/kai/tickets``. The provider declares ``provides_own_credentials`` so
the manager neither mints the native ``main``/``mcp``/``data_apps`` scopes
(credentials no engine session could redeem) nor scope-blind-revokes the
engine's live per-turn tickets on resume/respawn (which would 401 an
in-flight answer for nothing).

Session ids are UUIDs (the engine stores ``body.id`` in a Postgres ``uuid``
column); both session creators — ``ChatManager.create_session`` and the
producer-side ``resolve_or_create_slack_session`` — mint them in that shape
when this provider is configured. A pre-existing ``chat_<hex>`` session
attached under this provider gets a DEAD handle that answers every message
with a clear error frame instead of an opaque engine 400 or a bare WS drop.

Lifecycle mapping: the handle holds no remote resource, ``resume`` builds a
fresh handle for the same chat id, and ``keepalive`` is a no-op. A handle only resolves ``wait()``
non-zero when its internal loop dies unexpectedly — the manager's
crash-respawn then rebuilds it, and conversation continuity comes from the
engine's own store rather than a restore-context upload (``stage_file`` is
deliberately not implemented).

Known limitations, stated rather than implied (also in docs/cloud-chat.md):
the engine does not surface token usage on its stream, but every engine LLM
call transits the broker, whose per-session turn counters
(``app/chat/turn_usage.py``) hydrate the usage-less assistant frame at
persist — so ``chat.daily_anthropic_spend_usd`` and
``chat.max_session_tokens`` DO meter engine sessions now, from
broker-observed (provider-reported) usage; agent
personas and memories DO reach an engine turn — ``GET /api/kai/workspace``
packs them into the per-session tarball (``_agent_workspace_members``) and a
scoped agent's tools resolve to a live ``AgentPrincipal`` at
``/api/kai/mcp`` — but the co-drive grant-intersection workspace still does
not (a co-session runs as a conversation without host data access), and the
agent memory WRITE side has no engine channel (the remember endpoint is
unreachable from the engine sandbox, so ``memory_write_mode`` is read-only
there); ``chat.per_tool_call_seconds`` and ``chat.tool_calls_per_turn_budget``
are enforced by the engine's own policies, not these knobs.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import re
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

# The question round-trip's model-facing wording and answer bounds, shared with
# the in-sandbox gate that runs the same round-trip on the other providers.
# `app.chat.runner` is stdlib-only at import time (the manager imports it for
# the same reason), so this costs nothing at startup. `sandbox_uploads` is
# the pure half of chat-upload delivery for a provider that mounts nothing —
# what a turn may carry, what the tarball carries, what fits neither — and
# `workdir` owns where a caller's uploads live, so the writer, the docker
# provider's symlink and this provider cannot drift onto three directories.
from app.chat import config as chat_config_live
from app.chat import pdf_conversion, runner, sandbox_uploads
from app.chat.config import ChatConfig

# The shared queue+EOF StreamReader shim and the str→bytes write coercion —
# the same cross-provider imports docker_provider.py already makes, so all
# three providers' handle streams behave identically for host-side readers.
from app.chat.provider import _coerce_to_bytes, _StreamReaderAdapter
from app.chat.tool_approvals import KAI_HOST_MCP_SERVER
from app.chat.turn_usage import last_call_prompt_tokens
from app.chat.types import Surface
from app.chat.workdir import UPLOADS_DIRNAME, UPLOADS_SYNC_MARKER, user_uploads_dir
from src.agent_runs import COMPLETION_EXECUTOR_END, COMPLETION_NOT_SUBMITTED, COMPLETION_UNVERIFIED, completion_verified
from src.mcp_images import scrub_tool_output

logger = logging.getLogger(__name__)

ACTIVITY_KINDS: tuple[str, ...] = ("starting", "thinking", "tool_input", "compacting")

#: ``sandbox_id`` namespace persisted via ``set_sandbox_ref`` — carries the
#: chat id so ``resume()`` (which may receive an empty env on legacy paths)
#: can rebuild a handle without any provider-side state.
_SANDBOX_ID_PREFIX = "kai-engine:"

_CONNECT_TIMEOUT_SECONDS = 15.0
#: The engine emits an ``:ping`` SSE comment every 30 s specifically so
#: intermediaries keep idle turns alive — four consecutive missed pings means
#: the stream is genuinely stalled, not merely quiet while a tool runs.
_SSE_READ_TIMEOUT_SECONDS = 120.0
#: Re-mint the session JWT when it has less runway than one generous turn.
_TOKEN_REFRESH_MARGIN_SECONDS = 15 * 60
#: Fallback for the approval card's ``timeout_seconds`` label when the spawn
#: env carries no ``AGNES_APPROVAL_TIMEOUT_SECONDS`` (the operator knob the
#: manager threads to every provider). The engine enforces the window, capped
#: at its own ``_ENGINE_APPROVAL_WINDOW_SECONDS``.
_APPROVAL_TIMEOUT_FALLBACK_SECONDS = 300
_ENGINE_APPROVAL_WINDOW_SECONDS = 300.0
#: Same, for the question card — its own knob (``AGNES_QUESTION_TIMEOUT_
#: SECONDS``) and, unlike the approval one, a window this provider actually
#: ENFORCES: the engine never auto-denies an interactive approval, so the
#: bound has to live here. Six times the approval window because the two
#: waits want opposite answers — see ``chat.question_timeout_seconds``.
_QUESTION_TIMEOUT_FALLBACK_SECONDS = 1800
#: How long teardown will wait for the engine to accept a stop for an
#: in-flight turn. Bounded because the alternative to a slow stop is a
#: slow pause on every idle session, and the orphan a missed stop leaves
#: is recoverable at the next message (see the conflict retry).
_STOP_BUDGET_SECONDS = 5.0
#: The engine's refusal when a chat already has a message in flight.
_CONFLICT_STATUS = 409
_RATE_LIMITED_STATUS = 429
_RATE_LIMIT_REFUSAL = "rate_limit"
_RUN_BUDGET_REFUSAL = "run_budget_exhausted"
_MONTHLY_BUDGET_REFUSAL = "budget_exhausted"
_FINISH_REASON_TO_STOP_REASON = {
    "stop": "end_turn",
    "length": "max_tokens",
    "content-filter": "refusal",
    "tool-calls": "tool_use",
}
_RETRY_SECONDS_IN_TEXT = re.compile(r"(\d{1,4})(?:\s*-\s*(\d{1,4}))?\s*seconds?", re.IGNORECASE)
_RUN_BUDGET_MESSAGE = (
    "This run reached its run budget, so the agent was stopped. "
    "The agent's owner can raise the run budget in the agent's execution settings."
)
_MONTHLY_BUDGET_MESSAGE = (
    "This agent has used up its monthly token budget, so it cannot answer until the next month. "
    "The agent's owner can raise the monthly token cap in the agent's boundaries settings."
)
_BUDGET_REFUSAL_MESSAGES = {
    _RUN_BUDGET_REFUSAL: _RUN_BUDGET_MESSAGE,
    _MONTHLY_BUDGET_REFUSAL: _MONTHLY_BUDGET_MESSAGE,
}
_PAUSED_REASON_TURN_BUDGET = "turn-budget"
TURN_PAUSED_KIND = "turn_paused"
TURN_PAUSED_MESSAGE = (
    "This answer was paused to prevent runaway spend: it was using an unusually large amount of AI in one go. "
    "Any background tasks it had started were stopped. "
    'Send "continue" to pick up where it left off.'
)
_COMPACTION_STARTED = "*Compacting conversation...*"
_COMPACTION_FINISHED = "*Conversation compacted.*"


def _refusal_names(body: Any) -> set[str]:
    names: set[str] = set()
    if isinstance(body, dict):
        for key in ("type", "code"):
            if isinstance(body.get(key), str):
                names.add(body[key])
        for key in ("detail", "error"):
            value = body.get(key)
            if isinstance(value, str):
                names.add(value)
            elif isinstance(value, dict):
                names |= _refusal_names(value)
    return names


def _retry_after_seconds(resp: httpx.Response, body: Any) -> int | None:
    header = resp.headers.get("retry-after", "").strip()
    try:
        seconds = float(header)
    except ValueError:
        seconds = -1.0
    if 0 <= seconds < 86400:
        return max(1, math.ceil(seconds))
    message = body.get("message") if isinstance(body, dict) else None
    named = [int(m.group(2) or m.group(1)) for m in _RETRY_SECONDS_IN_TEXT.finditer(str(message or ""))]
    return max(named) if named else None


def _rate_limited_message(retry_after: int | None) -> str:
    if retry_after is None:
        return "You're sending messages too quickly. Wait a moment and try again."
    unit = "second" if retry_after == 1 else "seconds"
    return f"You're sending messages too quickly. Wait {retry_after} {unit} and try again."


#: How long a pre-warm may take before Agnes stops waiting on it. Generous,
#: because the engine does the whole pre-model envelope behind this route (a
#: container start, the workspace materialization, an SDK process boot and the
#: MCP connects it blocks on) — but bounded, because a pre-warm is speculative
#: work nobody is waiting on and must never hold a task open indefinitely.
_PREPARE_TIMEOUT_SECONDS = 90.0
_CLOSE_TIMEOUT_SECONDS = 30.0

#: The one tool whose approval request is not an approval request at all.
#:
#: The engine parks ``AskUserQuestion`` on the approval channel and merges the
#: decision's ``answers`` into the SDK's ``updatedInput`` — so on this provider
#: that channel IS the question round-trip, and it is translated into Agnes's
#: own question card rather than an approval card (see ``_raise_question``).
#: Matched by exact name, never by a "read-only tools" inference: whether a tool
#: mutates is a property of the tool, not of its name.
_QUESTION_TOOL = "AskUserQuestion"
_REMEMBER_TOOL = "mcp__host__remember"
_POSTING_TOOLS = frozenset(
    f"mcp__{KAI_HOST_MCP_SERVER}__{tool}"
    for tool in (
        "post_to_conversation",
        "task_continue",
        "agent_task_list",
        "ask_contact",
        "task_wait",
        "my_schedules_list",
        "my_schedule_set",
        "my_schedule_delete",
        "my_task_start",
        "my_settings_get",
        "my_settings_update",
        "my_settings_undo",
        "remember_standing_instruction",
        "agent_schedule_propose",
        "channel_reply_propose",
        "channel_reply_send",
        "channel_thread_wait",
        "agent_schedule_list",
        "create_agent_from_conversation",
        "agent_creation_undo",
        "agent_settings_update",
        "agent_settings_undo",
        "agent_settings_get",
        "agent_secret_offer",
        "hand_off_to_agent",
    )
)

#: Reason line of an engine approval card. The engine's sandbox auto-approves
#: an MCP tool only when its ``tools/list`` entry carries
#: ``annotations.readOnlyHint: true`` and raises ``tool-approval-request`` for
#: everything else — so the one thing the reader needs to know is that this
#: tool is not declared read-only, which is what separates a harmless search
#: from a real write. Foundation tools declare it via ``@tool(read_only=…)``,
#: passthrough tools via ``tool_registry.mutating`` (issue #2161).
_APPROVAL_REASON = "This tool is not marked read-only, so the engine asks before running it."
ENGINE_RESOLVED_APPROVAL_REASON = "the engine resolved this approval before it was answered"


#: The plan-mode exit. Named here for the same reason `_QUESTION_TOOL` is:
#: the engine treats every tool alike, and this one is not — its approval
#: card has to carry the plan, and it must never be remembered for the
#: session, because the next plan is a different plan. Mirrors the native
#: runner's PLAN gate (`app/chat/runner.py::_check_plan_exit`), so the two
#: providers put the same decision in front of a user (#2693).
_PLAN_EXIT_TOOL = "ExitPlanMode"

#: The native gate's cap, read from it rather than copied: both providers
#: must put the same bound on the same card, and a second literal is how the
#: two drift apart the next time one of them changes. A plan over it is
#: refused, never shown truncated (`_refuse_plan`).
_PLAN_MAX_CHARS = runner._PLAN_MAX_CHARS

_MANDATE_AUTHORIZED_TOOLS = frozenset(
    f"mcp__{KAI_HOST_MCP_SERVER}__{name}"
    for name in (
        "wallet_paid_fetch",
        "wallet_status",
        "wallet_discover",
        "wallet_buy_access",
        "wallet_access_list",
        "wallet_access_share",
        "wallet_access_usage",
        "apify_search_actors",
        "apify_fetch_actor_details",
        "apify_call_actor",
        "apify_get_actor_run",
        "apify_get_dataset_items",
    )
)


def _session_key(tool_name: str, args: Any) -> str:
    """``"Allow for session"`` key: the tool AND its arguments.

    Mirrors ``app.chat.runner.ApprovalGate._check_mcp_tool`` — approving one
    call must not pre-approve the next one with different arguments (the
    blast radius of "for session" stays the identical call). ``sort_keys`` so
    two argument dicts that differ only in key order are the same call.
    """
    try:
        arguments = json.dumps(args, ensure_ascii=False, sort_keys=True, default=str)
    except (TypeError, ValueError):  # pragma: no cover - defensive
        arguments = str(args)
    return f"{tool_name} {arguments}"


def _default_mint(user_email: str, session_id: str) -> tuple[str, int]:
    """Mint the engine session JWT via the host wiring's own helper.

    Late import: ``app.api.kai`` pulls FastAPI and the repo factories, none of
    which this module needs at import time (tests inject a fake mint).
    """
    from app.api.kai import mint_engine_session_token

    return mint_engine_session_token(user_email, session_id)


def _default_history_seed(session_id: str) -> str | None:
    from src.voice.lifecycle import engine_handoff_context

    return engine_handoff_context(session_id)


def _default_profile_fingerprint(session_id: str) -> str:
    """The session's current ``sandbox_profile`` claim fingerprint, via the
    host wiring's own helper. Late import for the same reason as
    ``_default_mint`` (tests inject a fake fingerprint fn)."""
    from app.api.kai import sandbox_profile_fingerprint

    return sandbox_profile_fingerprint(session_id)


def _budget_refusal(session_id: str, ttl_s: int) -> str | None:
    from app.api.broker_agent_policy import session_budget_refusal

    return session_budget_refusal(session_id, ttl_s)


def _run_budget_sets_fuse(session_id: str) -> bool:
    from app.agent_execution_policy import ENGINE_TURN_SPEND_FUSE_USD, load_effective_profile
    from src.repositories import chat_session_repo

    session = chat_session_repo().get_session(session_id)
    agent_id = getattr(session, "agent_id", None) if session is not None else None
    if not agent_id:
        return False
    budget = (load_effective_profile(agent_id) or {}).get("run_budget_usd")
    return budget is not None and float(budget) <= ENGINE_TURN_SPEND_FUSE_USD


class _FrameReader(_StreamReaderAdapter):
    """The shared stdout adapter plus dict-level framing.

    ``feed_frame`` owns the newline framing so no caller can emit a torn
    line; everything else (EOF sentinel, ``readline``, size-honoring
    ``read``) is the same class the docker handles expose, so
    host-side readers see identical stream semantics on all three providers.
    """

    def feed_frame(self, frame: dict) -> None:
        self.feed((json.dumps(frame) + "\n").encode("utf-8"))


class _StdinFrames:
    """asyncio.StreamWriter-like adapter parsing the manager's stdin frames.

    The manager writes one newline-terminated JSON frame per ``write`` +
    ``drain`` pair, but this buffers and splits defensively so a coalesced or
    torn write cannot desync the stream.
    """

    def __init__(self, queue: asyncio.Queue[dict]) -> None:
        self._queue = queue
        self._buf = bytearray()
        self._closed = False

    def write(self, data) -> None:
        if self._closed:
            raise RuntimeError("stdin closed")
        self._buf.extend(_coerce_to_bytes(data))

    async def drain(self) -> None:
        while True:
            idx = self._buf.find(b"\n")
            if idx == -1:
                return
            line = bytes(self._buf[: idx + 1])
            del self._buf[: idx + 1]
            if not line.strip():
                continue
            try:
                frame = json.loads(line)
            except json.JSONDecodeError:
                logger.warning("kai engine handle: dropping non-JSON stdin line")
                continue
            if isinstance(frame, dict):
                self._queue.put_nowait(frame)

    def close(self) -> None:
        self._closed = True

    async def wait_closed(self) -> None:
        return None


@dataclass
class _AttachmentPlan:
    parts: list[dict]
    text: str
    delivered: list
    reported_undeliverable: list
    progress: dict[str, dict]
    progress_notes: list[str] = field(default_factory=list)
    progress_advanced: bool = False
    completed_sidecars: list = field(default_factory=list)
    capped_sidecars: list = field(default_factory=list)
    part_limit: int = 0


class _TurnStop:
    def __init__(self) -> None:
        self.task: asyncio.Task
        self.closed = False
        self.settling = False


_CONTINUE_DELIVERY_TEXT = "[Agnes: continuing delivery of a large attachment]"

_MAX_AUTO_CONTINUATION_STREAK = 40


class _TurnState:
    """Frame-translation state for one engine turn."""

    def __init__(self) -> None:
        #: Text deltas per part id, in first-seen order. One structure for
        #: open and closed segments alike: ``text-start``/``text-end`` need no
        #: bookkeeping, a stream that dies mid-segment still contributes what
        #: it streamed, and a straggler delta after ``text-end`` appends to
        #: its own part instead of re-opening it out of order.
        self.parts: dict[str, list[str]] = {}
        #: toolCallId → tool name, for approval cards raised after the input.
        self.tool_names: dict[str, str] = {}
        #: toolCallId → args, for the approval card's command preview.
        self.tool_args: dict[str, Any] = {}
        #: Approval cards raised and not yet resolved (by a web decision, an
        #: engine-side outcome, or turn-end retirement — whichever is first).
        self.pending_approvals: set[str] = set()
        self.approval_raised_at: dict[str, float] = {}
        #: toolCallId → ``_session_key`` of the call a raised card is about,
        #: so an ``allow_session`` decision knows WHICH call to remember.
        self.approval_keys: dict[str, str] = {}
        #: Question cards raised and not yet answered. Kept apart from the
        #: approvals: the two retire through different frames, and membership
        #: here is also the single-resolution claim (see ``_resolve_question``).
        self.pending_questions: set[str] = set()
        #: request_id → its `_expire_question` sleeper, so a question answered
        #: promptly does not leave a task asleep for the rest of its timeout
        #: (30 minutes by default). Without this the handle held one live task
        #: per question asked, for as long as each question's window lasted,
        #: however fast the person answered (Devin review round 4).
        self.question_expiries: dict[str, asyncio.Task] = {}
        #: SSE payloads that failed to parse — counted so a contract drift
        #: does not degrade into a silently empty answer (the same reason
        #: the CLI's SSE consumer keeps a drop counter).
        self.dropped_events = 0
        self.turn_id: str | None = None
        self.finish_observed = False
        self.finish_reason: str | None = None
        self.step_finish_reason: str | None = None
        self.failed = False
        self.local_cause: str | None = None
        self.compactions = 0
        self.compaction_open = False
        self.compaction_prompt_tokens: list[int | None] = []
        self.engine_ended = False
        self.paused_for_spend = False
        self.run_budget_spent = False

    def note_cause(self, cause: str) -> None:
        if self.local_cause is None:
            self.local_cause = cause

    def end_facts(self, *, stop_requested: bool) -> dict:
        reason = self.finish_reason or self.step_finish_reason
        failed = self.failed or reason == "error"
        stop_reason = None
        if isinstance(reason, str) and reason != "error":
            stop_reason = _FINISH_REASON_TO_STOP_REASON.get(reason, "other")
        cause = self.local_cause or ("turn_spend_fuse" if self.paused_for_spend else None)
        cause = cause or ("cancel_requested" if stop_requested else None)
        terminal_observed = self.finish_observed and stop_reason is not None and not failed
        return {
            "local_cause": cause,
            "terminal_observed": terminal_observed,
            "stop_reason": stop_reason,
            "is_error": True if failed else None,
            "context_exhausted": False,
            "result_attributed": True,
            "background_tasks_pending": None,
            "compactions_complete": (terminal_observed or self.paused_for_spend) and not self.compaction_open,
        }

    def text(self) -> str:
        # Blank line between parts — the same block join the runner applies
        # to consolidated TextBlocks.
        return "\n\n".join(p for p in ("".join(deltas).strip() for deltas in self.parts.values()) if p)


def _engine_window(configured_seconds: int) -> int:
    return max(1, min(configured_seconds, int(_ENGINE_APPROVAL_WINDOW_SECONDS)))


def _engine_resolution(raised_at: float | None, window_seconds: float = _ENGINE_APPROVAL_WINDOW_SECONDS) -> str:
    if raised_at is not None and time.monotonic() - raised_at >= window_seconds - 1:
        return "timeout"
    return "cancelled"


def _resolution_label(decision: str, approved: bool) -> str:
    """The ``approval_resolved`` frame's ``decision``: the one submitted, or
    ``deny`` for anything not approved — except an unattended auto-denial,
    which keeps its own label exactly as the native runner reports it, so the
    manager can tell "nobody was there to approve" from a human's deny
    (``ChatManager`` counts those for the run's ``needs_attention`` status).
    The engine itself still only ever receives ``approved: false``."""
    if approved:
        return decision
    return "unattended" if decision == "unattended" else "deny"


def _reconcile_sidecar_progress(stored: dict[str, dict], memory: dict[str, dict]) -> dict[str, dict]:
    merged = dict(stored)
    for name, mem_state in memory.items():
        cur_state = merged.get(name)
        if not isinstance(cur_state, dict):
            merged[name] = mem_state
            continue
        try:
            mem_offset = int(mem_state.get("offset", 0))
            cur_offset = int(cur_state.get("offset", 0))
        except (TypeError, ValueError, AttributeError):
            continue
        if mem_offset > cur_offset:
            merged[name] = mem_state
    return merged


class KaiEngineHandle:
    """SandboxHandle adapter driving one chat's turns against the engine.

    ``fail_reason`` builds a DEAD handle: it emits the reason as an error
    frame at boot and again for every ``user_msg``, and never contacts the
    engine — the legible surface for a session whose id the engine cannot
    accept (see ``KaiEngineProvider.spawn``).
    """

    def __init__(
        self,
        *,
        chat_id: str,
        user_email: str,
        base_url: str,
        mint: Callable[[str, str], tuple[str, int]],
        profile_fingerprint: Callable[[str], str] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        approval_timeout_seconds: int = _APPROVAL_TIMEOUT_FALLBACK_SECONDS,
        question_timeout_seconds: int = _QUESTION_TIMEOUT_FALLBACK_SECONDS,
        approvals_enabled: bool = True,
        approval_timeout_reply: str = "",
        fail_reason: str | None = None,
        uploads_dir: Path | None = None,
        chat_config: ChatConfig | None = None,
        history_seed: Callable[[str], str | None] | None = None,
    ) -> None:
        self.pid = 1  # no host process; a stable placeholder for set_sandbox_ref
        self.sandbox_id = f"{_SANDBOX_ID_PREFIX}{chat_id}"
        self._chat_id = chat_id
        from app.chat.runtime_handoff import engine_chat_key

        self._engine_key = engine_chat_key(chat_id)
        self._user_email = user_email
        self._base_url = base_url.rstrip("/")
        self._mint = mint
        self._profile_fingerprint = profile_fingerprint or _default_profile_fingerprint
        self._approval_timeout_seconds = _engine_window(approval_timeout_seconds)
        self._approval_timeout_reply = approval_timeout_reply
        self._question_timeout_seconds = question_timeout_seconds
        self._approvals_enabled = approvals_enabled
        self._fail_reason = fail_reason
        self._chat_config = chat_config or ChatConfig()
        self._history_seed = history_seed
        self._token: str | None = None
        self._token_expires_at = 0
        #: The fingerprint (``sandbox_profile`` claim, stably serialized) the
        #: CURRENT ``self._token`` was minted with. ``None`` only until the
        #: first mint — ``self._token`` being ``None`` already forces that
        #: mint regardless, so the sentinel never needs to compare equal to a
        #: real fingerprint.
        self._token_profile_fingerprint: str | None = None
        self._client = httpx.AsyncClient(
            transport=transport,
            timeout=httpx.Timeout(
                connect=_CONNECT_TIMEOUT_SECONDS,
                read=_SSE_READ_TIMEOUT_SECONDS,
                write=_CONNECT_TIMEOUT_SECONDS,
                pool=_CONNECT_TIMEOUT_SECONDS,
            ),
        )
        self._frames: asyncio.Queue[dict] = asyncio.Queue()
        self.stdin = _StdinFrames(self._frames)
        self.stdout = _FrameReader()
        self.stderr = _FrameReader()
        self.stderr.feed_eof()
        self._exit: asyncio.Future[int] = asyncio.get_running_loop().create_future()
        self._turn_task: asyncio.Task | None = None
        #: The in-flight turn's translation state — so a web approval decision
        #: (which arrives outside the turn task) can retire the card from the
        #: same pending set the turn's own resolution paths use, keeping every
        #: card resolved exactly once.
        self._turn_state: _TurnState | None = None
        #: Calls (tool + arguments) the user answered "Allow for session" on.
        #: Lives as long as this handle — the live session on this gateway —
        #: which is the same lifetime the native runner's gate gives its own
        #: set: a pause/resume or a respawn starts over, and asks again.
        self._session_approved: set[str] = set()
        #: ``(text, turn_id)`` of user messages waiting behind the running
        #: turn; ``turn_id`` is the manager's id for that turn (``None`` when
        #: the frame carries none).
        self._pending_msgs: list[tuple[str, str | None]] = []
        #: The manager's id for the running turn, and queued turns a
        #: turn-targeted cancel dropped before they started — the same
        #: bookkeeping the in-sandbox runner keeps (``runner._real_agent_loop``).
        self._running_turn_id: str | None = None
        self._dropped_turn_ids: set[str] = set()
        #: Fire-and-forget control posts (stop/approval) — held strongly (a
        #: bare create_task result is only weakly referenced and can be
        #: GC-collected mid-flight, silently dropping a stop or a deny) and
        #: cancelled at teardown before the shared client closes.
        self._side_tasks: set[asyncio.Task] = set()
        #: True between a cancel frame and the turn's end — the engine answers
        #: a stop by erroring the stream, but that outcome is what the user
        #: asked for, so it must not surface as an error card (the runner eats
        #: its interrupt exception for the same reason).
        self._stop_requested = False
        self._turn_stop: _TurnStop | None = None
        self._interrupt_epoch = 0
        self._continuation_requested_epoch: int | None = None
        #: The caller's chat uploads directory, or None for a session that has
        #: none (a co-drive session links no personal workspace). Read fresh on
        #: every turn — the point is the file that lands mid-conversation.
        self._uploads_dir = uploads_dir
        #: name -> stamp for uploads this handle has put in the sandbox,
        #: recorded only once the engine ACCEPTED the turn carrying them.
        self._delivered_uploads: dict[str, tuple[int, int, int]] = {}
        #: name -> stamp for uploads this handle has already told the agent it
        #: could not deliver. Said once per file, not once per turn: the scan
        #: is over the whole uploads directory, so an unreported file would
        #: have gone on steering every later answer back to a deck nobody
        #: asked about again. A re-upload is a new stamp and is worth saying
        #: again.
        self._reported_undeliverable: dict[str, tuple[int, int, int]] = {}
        self._capped_parts: dict[str, int] = {}
        self._last_turn_sidecar_progress: dict[str, dict] = {}
        self._last_turn_progress_advanced = False
        self._sidecar_progress_memory: dict[str, dict] = {}
        self._sidecar_progress_memory_set_at = 0.0
        self._current_turn_is_continuation = False
        self._auto_continuation_streak = 0
        self._main_task = asyncio.create_task(self._main_loop())

    # --- SandboxHandle contract ------------------------------------------

    async def wait(self) -> int:
        return await self._exit

    async def kill(self, *, grace_sec: float = 5.0) -> None:
        if self._main_task is not None and not self._main_task.done():
            self._main_task.cancel()
        if self._main_task is not None:
            try:
                await self._main_task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001 - teardown is best-effort
                pass
        await self._close_resources()
        if not self._exit.done():
            self._exit.set_result(0)

    # --- teardown ---------------------------------------------------------

    async def _close_resources(self) -> None:
        """Everything a dying handle must release, shared by ``kill()`` and
        the main loop's own crash path: the in-flight turn, the control
        posts, the frame stream, and the HTTP client — so a crashed handle
        (which the manager replaces without ever calling ``kill``) leaks
        neither an SSE-consuming orphan turn nor a connection pool."""
        turn_in_flight = self._turn_task is not None and not self._turn_task.done()
        doomed = [t for t in [self._turn_task, *self._side_tasks] if t is not None and not t.done()]
        for task in doomed:
            task.cancel()
        for task in doomed:
            try:
                await task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001 - teardown is best-effort
                pass
        self._side_tasks.clear()
        # Cancelling the turn task only stops US reading the turn; the engine
        # keeps processing the message and will refuse the next one with a
        # 409 conflict. `pause` is a plain teardown and the manager's
        # crash-respawn is another, so this is the ordinary path, not an edge
        # case. Awaited rather than spawned: side tasks are cancelled just
        # above and the shared client closes just below.
        # Unconditional on `turn_in_flight`, NOT gated on `_stop_requested`.
        # A cancel posts its stop as a SIDE TASK, and the loop above cancels
        # every side task — so a teardown arriving just after Stop kills the
        # stop request in flight, and skipping the replacement here because
        # "a stop was already requested" leaves the engine processing an
        # answer nobody will read (Devin Review on #2022). Re-posting a stop
        # the engine already honoured is a no-op; not posting one is not.
        if turn_in_flight:
            await self._stop_within_budget("teardown")
        self.stdout.feed_eof()
        try:
            await self._client.aclose()
        # closing a client must not fail teardown
        except Exception:
            logger.debug("kai engine handle: client close failed", exc_info=True)

    # --- auth --------------------------------------------------------------

    def live_bearer(self) -> str | None:
        if self._token is None or self._token_expires_at - int(time.time()) < _TOKEN_REFRESH_MARGIN_SECONDS:
            return None
        return self._token

    async def _bearer(self) -> str:
        """The session JWT, re-minted when its remaining life gets short OR
        the ``sandbox_profile`` claim it carries has gone stale.

        The mint is synchronous repo work (the ``kai_session`` credential row),
        so it runs off the event loop. Re-minting never revokes the previous
        token — both stay valid to their own ``exp``, the same coexistence the
        external ``/api/kai/sessions`` consumers rely on.

        The session JWT lives up to 12 h (``_SESSION_TTL_SECONDS``) and is
        reused turn over turn with only a 15-minute refresh margin — nowhere
        near tight enough for an operator lowering an
        ``agents.execution.*_ceiling`` or an owner editing the agent's
        execution profile to reach an open session's NEXT turn, only its next
        token refresh up to 12 h later. So every turn re-checks the current
        claim fingerprint (one cheap repo read, same one the mint itself would
        do) and forces a re-mint the moment it differs from the one the cached
        token carries — the profile the engine sees is never staler than one
        turn old, cache or no cache.
        """
        now = int(time.time())
        token = self._token
        try:
            current_fingerprint = await asyncio.to_thread(self._profile_fingerprint, self._chat_id)
        except Exception:
            # The check is a freshness optimisation, not the enforcement: the
            # mint recomputes the claim itself and the broker re-checks the
            # spend cap on every completion. An unreadable fingerprint keeps
            # the cached token rather than failing the turn.
            logger.warning("kai engine: sandbox_profile fingerprint check failed for %s", self._chat_id, exc_info=True)
            current_fingerprint = self._token_profile_fingerprint
        stale = (
            token is None
            or self._token_expires_at - now < _TOKEN_REFRESH_MARGIN_SECONDS
            or current_fingerprint != self._token_profile_fingerprint
        )
        if stale:
            minted, self._token_expires_at = await asyncio.to_thread(self._mint, self._user_email, self._chat_id)
            self._token = minted
            self._token_profile_fingerprint = current_fingerprint
            return minted
        return token

    # --- frame consumption ---------------------------------------------------

    async def _main_loop(self) -> None:
        """Consume stdin frames; drive turns; keep cancel/approval live mid-turn.

        The queue is consumed continuously — a turn runs as its own task so a
        ``cancel`` or ``approval_decision`` arriving mid-stream acts on the
        in-flight turn instead of queueing behind it. ``user_msg`` frames that
        land mid-turn are buffered and sent one at a time afterwards (the
        engine 409s concurrent turns per chat), which is the same
        keep-for-after-the-turn ordering the in-sandbox runner applies.
        """
        get_task: asyncio.Task | None = None
        try:
            if self._fail_reason:
                self._emit_fail_reason()
            while True:
                # ONE persistent get() across iterations, replaced only after
                # its item is consumed — never cancelled. Cancelling a pending
                # Queue.get each lap (the obvious shape) has a lost-wakeup
                # window: an item delivered between the wait() wake-up and the
                # cancel lands in the about-to-die task and is silently
                # dropped — a swallowed user message or cancel.
                if get_task is None:
                    get_task = asyncio.ensure_future(self._frames.get())
                waits = {get_task}
                if self._turn_task is not None:
                    waits.add(self._turn_task)
                done, _ = await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)
                frame: dict | None = None
                if get_task in done:
                    frame = get_task.result()
                    get_task = None
                if self._turn_task is not None and self._turn_task in done:
                    self._turn_task = None
                    self._running_turn_id = None
                # Ordering when a frame and a turn-end land in the same wake:
                # control frames FIRST (a cancel/decision was aimed at the
                # turn that just ended — with it gone they no-op instead of
                # hitting the next turn), then the buffered next turn, then a
                # new user_msg (so it queues BEHIND the buffered one and send
                # order is preserved).
                if frame is not None and frame.get("type") != "user_msg":
                    self._dispatch(frame)
                while self._turn_task is None and self._pending_msgs:
                    self._start_turn(*self._pending_msgs.pop(0))
                if frame is not None and frame.get("type") == "user_msg":
                    self._dispatch(frame)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("kai engine handle: main loop died for %s", self._chat_id)
            await self._close_resources()
            if not self._exit.done():
                # Non-zero: let the manager's crash-respawn rebuild the handle.
                self._exit.set_result(1)
        finally:
            # The persistent get() outlives the loop on cancellation — reap it
            # or it leaks as a forever-pending task on the queue.
            if get_task is not None and not get_task.done():
                get_task.cancel()

    def _emit_fail_reason(self, completion: str = COMPLETION_UNVERIFIED) -> None:
        self.stdout.feed_frame({"type": "error", "kind": "engine_session_unusable", "message": self._fail_reason})
        self.stdout.feed_frame({"type": "done", "completion": completion})

    def _dispatch(self, frame: dict) -> None:
        kind = frame.get("type")
        if kind == "user_msg":
            if self._fail_reason:
                # Dead handle: answer every attempt with the reason — the
                # boot-time copy can predate the client's WS seat, so this is
                # the delivery that reliably reaches a human.
                self._emit_fail_reason(COMPLETION_NOT_SUBMITTED)
                return
            text = str(frame.get("text", ""))
            turn_id = frame.get("turn_id")
            if self._turn_task is not None and not self._turn_task.done():
                self._pending_msgs.append((text, turn_id))
            else:
                self._start_turn(text, turn_id)
        elif kind == "cancel":
            target = frame.get("turn_id")
            active = self._turn_task is not None and not self._turn_task.done()
            if target and not (active and (self._running_turn_id is None or target == self._running_turn_id)):
                # A turn-targeted cancel never stops ANOTHER turn: a queued
                # target is dropped before it starts; a finished one is moot.
                if any(tid == target for _, tid in self._pending_msgs):
                    self._dropped_turn_ids.add(target)
                return
            if self._turn_stop is not None and self._turn_stop.settling:
                return
            if self._turn_task is not None and not self._turn_task.done():
                self._stop_requested = True
                self._interrupt_epoch += 1
                for t, tid in self._pending_msgs:
                    if t == _CONTINUE_DELIVERY_TEXT and tid is not None:
                        self._dropped_turn_ids.add(tid)
                self._pending_msgs = [
                    m for m in self._pending_msgs if not (m[0] == _CONTINUE_DELIVERY_TEXT and m[1] is None)
                ]
                self._request_turn_stop()
        elif kind == "approval_decision":
            request_id = str(frame.get("request_id", ""))
            decision = str(frame.get("decision", ""))
            if request_id:
                self._spawn_side_task(self._post_approval(request_id, decision, change=str(frame.get("change") or "")))
        elif kind == "question_answer":
            self._dispatch_question_answer(frame)
        # ticket_push (native egress credentials) has no engine meaning — the
        # engine mints its own per-turn tickets at /api/kai/tickets.

    def _dispatch_question_answer(self, frame: dict) -> None:
        """Route one ``question_answer`` stdin frame to the engine.

        The three non-answered outcomes deny the parked tool call with the
        runner's own wording, so the model reads the same sentence whichever
        runtime asked the question. ``unattended`` is manager-originated only
        (``ChatManager._resolve_if_unattended``) — a client cannot set it.
        """
        state = self._turn_state
        request_id = str(frame.get("request_id", ""))
        if state is None or not request_id:
            # No turn in flight: the card was already retired at turn end, so
            # there is nothing parked for this answer to unblock.
            return
        if frame.get("unattended"):
            self._spawn_side_task(
                self._resolve_question(state, request_id, "unattended", reason=runner.QUESTION_UNATTENDED_MESSAGE)
            )
            return
        # Re-validated here even though the manager hardens the payload: these
        # strings are interpolated into the model's tool result, and the frame
        # crossed a process boundary from a browser.
        answers = runner.clean_question_answers(frame.get("answers"))
        if frame.get("dismissed") or not answers:
            self._spawn_side_task(
                self._resolve_question(state, request_id, "dismissed", reason=runner.QUESTION_DISMISSED_MESSAGE)
            )
            return
        self._spawn_side_task(self._resolve_question(state, request_id, "answered", answers=answers))

    def _raise_question(self, state: _TurnState, tool_call_id: str) -> None:
        """Turn the engine's approval request for ``AskUserQuestion`` into
        Agnes's own question card.

        On this provider the approval channel IS the question channel: the
        engine merges whatever ``answers`` the decision carries into the SDK's
        ``updatedInput`` (the same ``{question: label}`` map the in-sandbox
        QuestionGate returns), and the tool renders its result from that. So an
        approval answered ``allow`` with NO answers does not mean "the user let
        the agent ask" — it means "the user was asked and said nothing", and
        the tool returns *The user did not answer the questions.* That is what
        a plain auto-allow shipped: #1974 removed the shield card in front of
        the question, and with it the only channel the answer had. The model
        announced a question, no card ever rendered, and the very same turn
        continued with its defaults (#2151).

        Raised regardless of the ``approvals_enabled`` kill-switch, for the
        reason the auto-allow gave: that switch exists so tool calls do not sit
        waiting on a human who is not there, and this one waits on the very
        person the answer is for. The in-sandbox runner agrees —
        ``AGNES_APPROVALS=off`` disables its ApprovalGate and leaves its
        QuestionGate armed.
        """
        args = state.tool_args.get(tool_call_id) or {}
        questions = args.get("questions") if isinstance(args, dict) else None
        if not isinstance(questions, list) or not questions:
            # Nothing renderable — the captured tool args carry no non-empty
            # `questions` list. Not a missing input event: reaching here at all
            # means `tool-input-available` DID arrive, since the branch that
            # calls this is keyed on the tool name that event recorded
            # (Copilot review). Allow it silently rather than park the turn on
            # a card the client would refuse to draw (`renderQuestionRequest`
            # drops a frame with no questions), and silently for the same
            # reason `_post_approval` documents: no card was raised, so there
            # is none to retire.
            self._spawn_side_task(self._post_approval(tool_call_id, "allow", silent=True))
            return
        state.pending_questions.add(tool_call_id)
        self.stdout.feed_frame(
            {
                "type": "question_request",
                # As with the approval card, request_id IS the toolCallId: the
                # answer goes back to the engine on that same key.
                "request_id": tool_call_id,
                "questions": questions,
                "timeout_seconds": self._question_timeout_seconds,
            }
        )
        state.question_expiries[tool_call_id] = self._spawn_side_task(self._expire_question(state, tool_call_id))

    async def _expire_question(self, state: _TurnState, request_id: str) -> None:
        """Backstop for a question nobody answers.

        Unlike a write approval, the engine never auto-denies an interactive
        one — its sandbox waits ~24 h — so the bound has to live here or a
        session parks on a card forever. On its OWN knob, no longer the
        approval one: a question is the one tool call whose entire purpose is
        to wait for the person, and the five minutes an approval gets is how
        long a coffee takes.

        Firing it is not permission to carry on: the turn is STOPPED, not
        merely denied. The agent said it could not proceed without that
        answer, so whatever it did next would be guesswork — and asking the
        model nicely to stop is not the same as stopping it (the engine's own
        AI-3432 note: a prompt-only "don't retry" nudge did not hold). The
        in-sandbox runner does the identical thing through
        ``runner.TurnStopSignal.request_stop``.
        """
        await asyncio.sleep(self._question_timeout_seconds)
        # Past the sleep this task IS the resolution path — drop its own
        # registry entry so nothing tries to cancel it mid-flight.
        state.question_expiries.pop(request_id, None)
        if request_id not in state.pending_questions:
            # Answered (or retired) in the moment before this woke — the user
            # IS there, and nothing needs stopping.
            return
        await self._resolve_question(
            state,
            request_id,
            "timeout",
            reason=runner.question_timeout_message(self._question_timeout_seconds),
        )
        if self._turn_state is not state:
            # The turn this question belonged to is over, and the stop is
            # scoped to the CHAT, not to the tool call — so posting it now
            # would cancel whatever is running instead. That is reachable:
            # `_resolve_question` above discards the id and then awaits a
            # network POST, and in that window turn A's stream can end
            # (`_finish_turn` clears `_turn_state`) and `_main_loop` can start
            # a queued message as turn B. Killing the turn the user just asked
            # for is worse than not stopping one that already stopped itself
            # (Devin Review on #2484). The card is already retired as
            # `timeout`, which is the honest thing to leave on screen — and no
            # notice either, since nothing was stopped.
            logger.info(
                "kai engine handle: question %s on %s expired after its turn ended — not stopping the live turn",
                request_id,
                self._chat_id,
            )
            return
        # Set BEFORE the post, exactly as the `cancel` branch does: the engine
        # reports an interrupted run as an SSE `error` event, and `_translate`
        # suppresses those only while this flag is up. Without it one
        # successful stop reached the reader as an amber "no answer provided"
        # AND a red engine-failure notice (Devin Review on #2484).
        self._stop_requested = True
        stopped = await self._stop_within_budget("question-timeout")
        if not stopped:
            # Nothing was interrupted, so there is no interruption error to
            # suppress — and leaving the flag up would swallow a genuine
            # engine error for the rest of a turn that is still running.
            self._stop_requested = False
        if stopped:
            state.note_cause("human_input_timeout")
        if self._turn_state is not state:
            # The SAME race as the check above, on the OTHER side of the
            # await: `_stop_within_budget` posts to the engine and waits, and
            # in that window this turn can finish on its own (`_finish_turn`
            # clears `_turn_state`) — or even a queued message can already be
            # running as the next turn. Emitting the `human_input_timeout`
            # error now would persist an "interrupted" notice for a turn that
            # actually completed, or worse, attach it to whatever turn is
            # live by the time control returns. Nothing to post either way:
            # a stop that landed here
            # stopped a turn nobody is listening for any more, and a stop
            # that didn't land has nothing to report.
            logger.info(
                "kai engine handle: question %s on %s stop resolved after its turn ended — not posting a notice",
                request_id,
                self._chat_id,
            )
            return
        self.stdout.feed_frame(
            {
                "type": "error",
                "kind": "human_input_timeout",
                "message": (
                    runner.turn_stopped_no_answer_message() if stopped else runner.turn_stop_failed_no_answer_message()
                ),
                # Whether "pick up from here" is a safe offer — see the flag's
                # note beside the two functions in app/chat/runner.py.
                "resumable": stopped,
            }
        )

    async def _resolve_question(
        self,
        state: _TurnState,
        request_id: str,
        decision: str,
        *,
        answers: dict | None = None,
        reason: str | None = None,
    ) -> None:
        """Send one question outcome to the engine and retire the card.

        The pending-set membership check is the single-resolution claim: a
        Submit that races the timeout, or a duplicate frame from a reconnected
        client, finds the id already gone and does nothing — so the engine
        never sees two decisions for one parked tool call, and the client never
        sees two resolutions for one card.
        """
        if request_id not in state.pending_questions:
            return
        state.pending_questions.discard(request_id)
        # The card is retired, so its backstop has nothing left to do.
        # The card is retired, so its backstop has nothing left to do.
        self._cancel_question_expiry(state, request_id)
        answered = decision == "answered"
        body: dict = {"toolUseId": request_id, "approved": answered}
        if answered:
            body["answers"] = answers or {}
        elif reason:
            # A denial the USER authored: the engine persists an interactive
            # tool's reason onto the tool output and the sandbox hands it to
            # the SDK as the deny message, which is how the model ends up
            # reading the same words the in-sandbox gate returns.
            body["reason"] = reason
        try:
            token = await self._bearer()
            resp = await self._client.post(
                f"{self._base_url}/api/chat/{self._engine_key}/approval",
                headers={"Authorization": f"Bearer {token}"},
                json=body,
            )
            resp.raise_for_status()
        # the card must still be retired
        except Exception:
            logger.warning("kai engine handle: question answer post failed for %s", self._chat_id, exc_info=True)
            # Resolution BEFORE the terminal error, not after: `app.api.
            # agent_sessions._event_stream` and `cli/commands/chat.py::
            # _send_turn` both stop consuming at the first RUN_ERROR, so a
            # resolution emitted after one never reaches the client and the
            # card stays on screen with live buttons over a tool call that
            # will never receive the answer. Retired as "cancelled" because
            # this call claimed the request above — nothing else will resolve
            # it (spec Decision 8).
            self.stdout.feed_frame(
                {
                    "type": "question_resolved",
                    "request_id": request_id,
                    "decision": "cancelled",
                    "reason": "the answer could not be delivered to the engine",
                }
            )
            self.stdout.feed_frame(
                {
                    "type": "error",
                    "kind": "engine_question_failed",
                    "message": "The answer could not be delivered to the engine.",
                }
            )
            return
        frame: dict = {"type": "question_resolved", "request_id": request_id, "decision": decision}
        if answered and answers:
            frame["answers"] = answers
        self.stdout.feed_frame(frame)

    async def _refuse_plan(self, request_id: str, reason: str) -> None:
        """Deny a plan exit that cannot be put in front of a human whole,
        before any card is raised — no plan text, or more than the card can
        carry.

        The engine holds the complete call the moment it asks, so the only
        honest options are "show all of the plan" or "refuse it": an empty
        card approves a plan nobody saw, a truncated one executes the part
        nobody saw. ``reason`` is the native gate's own words
        (``runner.PLAN_MISSING_MESSAGE`` / ``runner.plan_too_long_message``),
        so the model gets the same instruction on either provider.

        No ``approval_resolved``: no card was drawn, so there is nothing to
        retire. A failed post is surfaced like any other undelivered
        decision, because the engine is left parked on the call.
        """
        try:
            token = await self._bearer()
            resp = await self._client.post(
                f"{self._base_url}/api/chat/{self._engine_key}/approval",
                headers={"Authorization": f"Bearer {token}"},
                json={
                    "toolUseId": request_id,
                    "approved": False,
                    "reason": reason,
                },
            )
            resp.raise_for_status()
        except Exception:
            logger.warning("kai engine handle: could not refuse a plan exit on %s", self._chat_id, exc_info=True)
            self.stdout.feed_frame(
                {
                    "type": "error",
                    "kind": "engine_approval_failed",
                    "message": "The approval decision could not be delivered to the engine.",
                    "request_id": request_id,
                    "card_state": "delivery_failed",
                }
            )

    async def _deny_abandoned_question(self, request_id: str) -> None:
        """Unblock a parked question the turn is walking away from.

        Frame-free and best-effort by design: the card was already retired by
        the caller, so there is nothing left to resolve on screen, and a 404
        here only means the engine resolved the call first — which is the
        outcome this post was trying to reach anyway.
        """
        try:
            token = await self._bearer()
            resp = await self._client.post(
                f"{self._base_url}/api/chat/{self._engine_key}/approval",
                headers={"Authorization": f"Bearer {token}"},
                json={
                    "toolUseId": request_id,
                    "approved": False,
                    "reason": runner.QUESTION_DISMISSED_MESSAGE,
                },
            )
            resp.raise_for_status()
        # the turn is already over
        except Exception:
            logger.debug(
                "kai engine handle: could not deny abandoned question %s on %s",
                request_id,
                self._chat_id,
                exc_info=True,
            )

    async def _stop_within_budget(self, why: str) -> bool:
        """Post a stop, bounded and best-effort. True when it landed.

        Every caller is already recovering from something — a teardown, an
        orphaned turn, a read timeout, a failed turn — so the stop must not
        add the client's own 120s read timeout on top of whatever went wrong
        (Devin Review on #2022). Five seconds is the same budget teardown
        always used; the other paths simply never had one.

        Failure is swallowed by design: a stop that cannot be delivered
        leaves the engine processing an answer nobody reads, which is bad,
        but raising here would replace it with a caller that cannot finish
        its own recovery, which is worse.
        """
        try:
            return await asyncio.wait_for(self._post_stop(), _STOP_BUDGET_SECONDS)
        except Exception:  # noqa: BLE001 - includes TimeoutError; recovery is best-effort
            logger.warning("kai engine handle: %s stop did not complete for %s", why, self._chat_id)
            return False

    def _request_turn_stop(self) -> None:
        current = self._turn_stop
        if current is not None and (
            current.closed
            or current.settling
            or not current.task.done()
            or (not current.task.cancelled() and current.task.exception() is None and current.task.result())
        ):
            return
        stop = _TurnStop()
        stop.task = self._spawn_side_task(self._post_turn_stop(stop))
        self._turn_stop = stop

    async def _post_turn_stop(self, stop: _TurnStop) -> bool:
        try:
            token = await self._bearer()
        except Exception:
            logger.warning("kai engine handle: stop could not get a bearer for %s", self._chat_id, exc_info=True)
            return False
        if stop.closed:
            return False
        try:
            return await asyncio.wait_for(self._post_stop(token), _STOP_BUDGET_SECONDS)
        except Exception:
            logger.warning("kai engine handle: stop did not complete for %s", self._chat_id)
            return False

    async def _settle_turn_stop(self) -> None:
        stop = self._turn_stop
        if stop is None:
            return
        stop.settling = True
        try:
            await asyncio.wait({stop.task}, timeout=_STOP_BUDGET_SECONDS)
        finally:
            stop.closed = True
            if not stop.task.done():
                stop.task.cancel()
                await asyncio.wait({stop.task})
            if not stop.task.cancelled():
                stop.task.exception()
            if self._turn_stop is stop:
                self._turn_stop = None

    def _spawn_side_task(self, coro) -> asyncio.Task:
        task = asyncio.create_task(coro)
        self._side_tasks.add(task)
        task.add_done_callback(self._side_tasks.discard)
        return task

    @staticmethod
    def _cancel_question_expiry(state: _TurnState, request_id: str) -> None:
        """Drop `request_id`'s expiry sleeper, cancelling it if it is still
        asleep.

        Never cancels the CURRENT task: the timeout path runs inside that very
        sleeper (`_expire_question` → `_resolve_question`), and cancelling
        itself there would abort the resolution it is in the middle of.
        """
        task = state.question_expiries.pop(request_id, None)
        if task is not None and task is not asyncio.current_task() and not task.done():
            task.cancel()

    def _start_turn(self, text: str, turn_id: str | None = None) -> None:
        if turn_id is not None and turn_id in self._dropped_turn_ids:
            # Cancelled while queued: never sent to the engine, but answered
            # with its own `done` so the manager's in-order count of
            # outstanding turns stays exact.
            self._dropped_turn_ids.discard(turn_id)
            self.stdout.feed_frame({"type": "done", "completion": COMPLETION_NOT_SUBMITTED})
            return
        if (
            text == _CONTINUE_DELIVERY_TEXT
            and self._continuation_requested_epoch is not None
            and self._continuation_requested_epoch != self._interrupt_epoch
        ):
            self._continuation_requested_epoch = None
            self.stdout.feed_frame({"type": "done", "completion": COMPLETION_NOT_SUBMITTED})
            return
        if text == _CONTINUE_DELIVERY_TEXT:
            self._continuation_requested_epoch = None
        self._stop_requested = False
        self._turn_stop = None
        self._running_turn_id = turn_id
        self._current_turn_is_continuation = text == _CONTINUE_DELIVERY_TEXT
        self._turn_task = asyncio.create_task(self._run_turn(text))

    # --- engine HTTP -----------------------------------------------------------

    async def _post_stop(self, token: str | None = None) -> bool:
        """POST the stop. Returns whether the engine accepted it.

        The return is new, and only the human-timeout path reads it: every
        other caller is already recovering from something and has nothing
        better to do with a failure than log it. That path does — it is about
        to tell the reader their turn stopped (Devin Review on #2484).
        """
        try:
            if token is None:
                token = await self._bearer()
            resp = await self._client.post(
                f"{self._base_url}/api/chat/{self._engine_key}/stop",
                headers={"Authorization": f"Bearer {token}"},
            )
            # `raise_for_status` as the approval post does: without it a 4xx/5xx
            # refusal reads as a successful stop, and the turn then hangs with
            # the composer locked until the SSE read timeout — the user pressed
            # Stop and nothing happened, with nothing in the log either.
            resp.raise_for_status()
            return True
        # a failed stop must not kill the handle
        except Exception:
            logger.warning("kai engine handle: stop failed for %s", self._chat_id, exc_info=True)
            return False

    def _approval_timeout_body(self) -> dict[str, Any]:
        body: dict[str, Any] = {"seconds": self._approval_timeout_seconds}
        if self._approval_timeout_reply:
            body["message"] = runner.mcp_timeout_message(self._approval_timeout_reply, self._approval_timeout_seconds)
            body["endTurn"] = self._approval_timeout_reply == runner.TIMEOUT_REPLY_CARD
        return body

    def _approval_body(self, request_id: str, approved: bool, change: str) -> dict[str, Any]:
        state = self._turn_state
        plan = state is not None and state.tool_names.get(request_id, "") == _PLAN_EXIT_TOOL
        if approved or not plan or not change.strip():
            return {"toolUseId": request_id, "approved": approved}
        return {"toolUseId": request_id, "approved": False, "reason": runner.plan_change_message(change.strip())}

    async def _post_approval(
        self,
        request_id: str,
        decision: str,
        *,
        silent: bool = False,
        remembered: bool = False,
        change: str = "",
    ) -> None:
        """Retire the card for a web approval decision, then forward it.

        ``request_id`` is the engine's ``toolCallId`` verbatim (that is what
        the approval_request frame carried). ``allow_session`` reaches the
        engine as a plain allow — its wire contract has no per-session grant —
        and is remembered here, keyed on the call (tool + arguments), so the
        engine's next request for that identical call is answered without a
        card (see ``_translate``). Remembered only once the engine has taken
        the decision: a post that failed approved nothing.

        ``silent`` suppresses the closing ``approval_resolved`` frame, for the
        one caller that answered an approval NO CARD was ever raised for (see
        ``_raise_question``'s no-questions branch). That frame retires a card; sent for a card
        the client never saw, it is a resolution of nothing. The error frame
        below is NOT silenced: a decision that failed to reach the engine
        leaves the tool call hanging either way, which the reader has to be
        told about. (Copilot review on #1985.)

        ``remembered`` is the third caller: a call answered from the
        ``_session_approved`` set. No card was raised for it either, but there
        IS a human decision behind it — the earlier "Allow for session" — and
        the frame is what the manager stamps onto the call's ``tool_call``
        (``_record_approval_on_tool_call``) so the tool line, live and on
        reload, says the call was let through by that grant instead of
        looking like a call nobody gated. The frame carries
        ``remembered: true`` so a consumer can tell it from a card's own
        resolution; the web client's ``resolveApprovalCard`` and the Slack
        sink both already tolerate a resolution for a card they never drew.
        """
        approved = decision in ("allow", "allow_session")
        # The pending-set membership check is the single-resolution claim —
        # the same one `_resolve_question` already makes. Claimed BEFORE any
        # await, so two decisions that race (a Submit against the expiry, a
        # duplicate from a reconnected client, an answer for a card this turn
        # never raised) cannot both get past it. Without it every non-empty id
        # was posted upstream, and the second post's 404 fed a terminal
        # `engine_approval_failed` error frame that ends the whole stream
        # (spec Decision 5).
        #
        # `silent`/`remembered` callers answer a call NO card was raised for,
        # so they legitimately hold no pending entry — they pass their own id
        # in and are exempt from the claim.
        state = self._turn_state
        claimed = silent or remembered
        if not claimed:
            if state is None or request_id not in state.pending_approvals:
                logger.info(
                    "kai engine handle: approval decision for unknown/already-resolved request %s — dropped",
                    request_id,
                )
                return
            state.pending_approvals.discard(request_id)
            state.approval_raised_at.pop(request_id, None)
        # The resolution goes out BEFORE the POST, not after it.
        #
        # What the frame MEANS, precisely: this card is retired and the
        # decision below is the one SUBMITTED for it — never that the engine
        # has applied it. Nothing on this stream ever promises application
        # (`Delivery`'s `delivered` says the same thing for the HTTP route),
        # and if the POST fails the error frame at the bottom of this method
        # carries the same `request_id` with `card_state: "delivery_failed"`.
        #
        # The claim above already retired this card locally, so the frame is
        # true the moment it is fed; feeding it after the network round trip
        # made the ORDER depend on scheduling instead. The engine is released
        # by this very POST, so it can be streaming the gated call's output
        # while this coroutine is still awaiting the response — and the reader
        # task can win. The client then paints a completed tool line under a
        # card that still has live buttons: the same defect the question path
        # was fixed for, and one flake of
        # `tests/test_kai_engine_stub.py::test_approval_scenario_blocks_the_
        # turn_until_a_decision_arrives` under parallel CI load.
        #
        # It also subsumes the old failure-path ordering (resolution before
        # the terminal `error`, which both the SSE stream and the CLI stop
        # consuming at): there is now no path on which the card is retired
        # late. What the failure branch below loses is the `cancelled`
        # decision it used to show; the card now carries the decision the USER
        # actually took, and the error frame — which is what ends the stream —
        # is what says it never reached the engine. Built as ONE dict literal
        # (never mutated afterwards): `tests/test_agent_sse.py`'s emitter/
        # mapper drift guard parses this module's AST and only sees literal
        # keys (spec Decision 8).
        if not silent:
            if remembered:
                self.stdout.feed_frame(
                    {
                        "type": "approval_resolved",
                        "request_id": request_id,
                        "decision": _resolution_label(decision, approved),
                        "remembered": True,
                    }
                )
            else:
                self.stdout.feed_frame(
                    {
                        "type": "approval_resolved",
                        "request_id": request_id,
                        "decision": _resolution_label(decision, approved),
                    }
                )
        try:
            token = await self._bearer()
            resp = await self._client.post(
                f"{self._base_url}/api/chat/{self._engine_key}/approval",
                headers={"Authorization": f"Bearer {token}"},
                json=self._approval_body(request_id, approved, change),
            )
            resp.raise_for_status()
        except Exception:
            logger.warning("kai engine handle: approval post failed for %s", self._chat_id, exc_info=True)
            # No second resolution here — the card was retired above, and two
            # resolutions for one card is exactly what the single-resolution
            # claim exists to prevent. The error frame carries the card's id
            # and `card_state: "delivery_failed"` instead (Devin review round
            # 7), so a consumer can mark THAT card as not-delivered rather than
            # having to infer it from a bare stream error: the resolution it
            # already drew said the decision was SUBMITTED, and this is what
            # says it never arrived.
            self.stdout.feed_frame(
                {
                    "type": "error",
                    "kind": "engine_approval_failed",
                    "message": "The approval decision could not be delivered to the engine.",
                    "request_id": request_id,
                    "card_state": "delivery_failed",
                }
            )
            return
        # The card was retired from the turn's pending set by the claim above
        # (or was never in it, for the silent/remembered callers), so the
        # engine's later tool-output — or turn end — cannot resolve it a
        # second time with a contradicting decision.
        # Remembered only once the engine has taken the decision: a post that
        # failed approved nothing, so a later identical call must ask again.
        if state is not None and decision == "allow_session":
            key = state.approval_keys.get(request_id)
            # A plan is never remembered: "approve every future plan
            # unasked" is not something this card can honestly offer, and
            # the native gate does not offer it either. The decision still
            # stands for THIS call — `_post_approval` already sent it — it
            # simply leaves nothing behind (#2693).
            if key and state.tool_names.get(request_id, "") != _PLAN_EXIT_TOOL:
                self._session_approved.add(key)

    def knows_approval(self, request_id: str) -> bool:
        """Whether this handle still holds ``request_id`` parked and unresolved.

        Synchronous and side-effect free, so `ChatManager.deliver_approval_
        decision` can ask BEFORE writing to stdin and report an honest
        `unknown_request` instead of an `accepted_local` for a decision this
        handle is about to drop on the floor (spec Decision 5). Duck-typed:
        the native runner handle has no such method and the manager's
        `getattr` lookup leaves it on today's path, where a duplicate answer
        is a harmless no-op at the gate.
        """
        state = self._turn_state
        return state is not None and request_id in state.pending_approvals

    def knows_question(self, request_id: str) -> bool:
        """Whether this handle still holds question ``request_id`` parked.

        The question twin of :meth:`knows_approval`, and for the same reason:
        ``_resolve_question`` claims membership in ``pending_questions`` and
        silently DROPS an id it does not hold, so without this probe
        ``ChatManager.deliver_question_answer`` wrote the frame, reported
        ``accepted_local``, and the caller waited forever for a resolution
        nobody would ever emit (Devin review round 2). Synchronous and
        side-effect free; duck-typed, so the native runner handle (where a
        duplicate answer is a harmless no-op at the gate) keeps today's path.
        """
        state = self._turn_state
        return state is not None and request_id in state.pending_questions

    def _attachment_parts(self, text: str) -> _AttachmentPlan:
        """The workspace tarball (``GET /api/kai/workspace``) carries the
        caller's ``uploads/`` whenever the engine builds a sandbox, but it is
        fetched only on a turn that starts a fresh SDK process. A file pasted
        into a running conversation therefore has exactly one route left: the
        turn's own ``file`` parts, which the engine writes into
        ``<workspace>/uploads/<name>`` on every turn, reconnect included. The
        composer already promised that path in the user's own message; this is
        what makes it true. See ``app/chat/sandbox_uploads.py``.

        What the sandbox already holds is the union of two things this handle
        did not both do: what the last tarball served for this chat carried
        (``archive_uploads``, recorded by the side that built it) and what
        this handle has itself shipped. Neither alone is enough — a pre-warm
        can materialize a payload before Agnes holds a handle at all, and a
        rebuilt handle inherits a sandbox it never filled.

        The undeliverable note therefore fires only on POSITIVE evidence: a
        file too large for a turn, and a record of a tarball that did not
        carry it. With no record the question has no answer here, and a false
        "I could not receive it" about a file the agent can in fact read is
        its own kind of wrong answer. It also fires once per file rather than
        once per turn — the scan is over the whole directory, not over this
        message's attachments.

        Both entry lists are RETURNED rather than recorded here: the engine
        has not seen them yet, and a turn that dies on the POST delivered no
        file and said nothing — so it must leave both pending for the next
        one, or a refusal costs the user a file AND the explanation.

        Never raises: an unreadable uploads directory costs the turn its
        attachments, never the turn.
        """
        if self._uploads_dir is None:
            return _AttachmentPlan(parts=[], text=text, delivered=[], reported_undeliverable=[], progress={})
        archived = sandbox_uploads.archive_uploads(self._chat_id)
        delivered = {**(archived or {}), **self._delivered_uploads}
        visible_names = sandbox_uploads.visible_upload_paths(self._user_email, self._chat_id)
        try:
            ship, too_big = sandbox_uploads.pending_turn_uploads(
                self._uploads_dir,
                delivered,
                budget_bytes=sandbox_uploads.turn_upload_budget(text),
                visible_names=visible_names,
                priority_names=frozenset(sandbox_uploads.referenced_upload_names([text])),
            )
            parts = [sandbox_uploads.file_part(entry) for entry in ship]
        except OSError:
            logger.warning("kai engine: could not read uploads for %s", self._chat_id, exc_info=True)
            return _AttachmentPlan(parts=[], text=text, delivered=[], reported_undeliverable=[], progress={})
        if ship:
            logger.info(
                "kai engine: attaching %d upload(s) to a turn of %s: %s",
                len(ship),
                self._chat_id,
                ", ".join(e.name for e in ship),
            )
        reported_undeliverable: list = []
        progress_notes: list[str] = []
        done_sidecars: list = []
        part_limit = chat_config_live.sidecar_max_parts(self._chat_config)
        if archived is not None:
            conversions = pdf_conversion.UploadConversions(self._user_email, self._chat_id)
            for entry in too_big:
                if entry.name in self._reported_undeliverable and conversions.retry_due(entry):
                    del self._reported_undeliverable[entry.name]
                if entry.name in self._reported_undeliverable and part_limit > self._capped_parts.get(
                    entry.name, part_limit
                ):
                    del self._reported_undeliverable[entry.name]
                    del self._capped_parts[entry.name]
            terminal = sandbox_uploads.load_sidecar_terminal(self._chat_id)

            def _terminal(entry) -> bool:
                recorded = terminal.get(entry.name)
                return recorded is not None and recorded[0] == entry.stamp and (recorded[1] or part_limit) >= part_limit

            unreported = [
                e for e in too_big if self._reported_undeliverable.get(e.name) != e.stamp and not _terminal(e)
            ]
            if unreported:
                logger.warning(
                    "kai engine: %d upload(s) too large to attach mid-turn on %s: %s",
                    len(unreported),
                    self._chat_id,
                    ", ".join(e.name for e in unreported),
                )
                remaining = sandbox_uploads.turn_upload_budget(text) - sum(e.size for e in ship)
                memory_ttl_s = chat_config_live.sidecar_progress_ttl_hours(self._chat_config) * 3600
                live_memory = (
                    self._sidecar_progress_memory
                    if time.monotonic() - self._sidecar_progress_memory_set_at < memory_ttl_s
                    else {}
                )
                sidecar_progress = _reconcile_sidecar_progress(
                    sandbox_uploads.load_sidecar_progress(self._chat_id, max_age_s=memory_ttl_s), live_memory
                )
                plan = sandbox_uploads.text_sidecars(
                    unreported,
                    remaining,
                    visible_names,
                    sidecar_progress,
                    max_parts=part_limit,
                    conversions=conversions,
                )
                notes = []
                if plan.sidecars:
                    parts.extend(sandbox_uploads.sidecar_part(s) for s in plan.sidecars)
                    notes.append(sandbox_uploads.sidecar_note(plan.sidecars))
                    done_sidecars = [s.source for s in plan.sidecars if not s.has_more and not s.capped]
                    progress_notes = [
                        message for message in map(sandbox_uploads.sidecar_progress_message, plan.sidecars) if message
                    ]
                if plan.failed:
                    notes.append(sandbox_uploads.undeliverable_note([e.name for e in plan.failed]))
                if plan.unreadable:
                    notes.append(sandbox_uploads.unreadable_note([e.name for e in plan.unreadable]))
                if plan.refused:
                    notes.append(sandbox_uploads.refused_note([e.name for e in plan.refused]))
                if plan.converting:
                    notes.append(sandbox_uploads.converting_note([e.name for e in plan.converting]))
                if plan.deferred:
                    notes.append(sandbox_uploads.deferred_note([e.name for e in plan.deferred]))
                if notes:
                    text = "\n\n".join([text, *notes])
                capped_sources = [s.source for s in plan.sidecars if s.capped]
                reported_undeliverable = [*plan.failed, *plan.unreadable, *plan.refused, *capped_sources]
                merged_progress = dict(sidecar_progress)
                for name, update in plan.progress_updates.items():
                    if update is None:
                        merged_progress.pop(name, None)
                    else:
                        merged_progress[name] = update
                return _AttachmentPlan(
                    parts=parts,
                    text=text,
                    delivered=[*ship, *done_sidecars],
                    reported_undeliverable=reported_undeliverable,
                    progress=merged_progress,
                    progress_notes=progress_notes,
                    progress_advanced=bool(plan.sidecars),
                    completed_sidecars=done_sidecars,
                    capped_sidecars=capped_sources,
                    part_limit=part_limit,
                )
        return _AttachmentPlan(parts=parts, text=text, delivered=ship, reported_undeliverable=[], progress={})

    async def _run_turn(self, text: str) -> None:
        try:
            await self._run_turn_inner(text)
        finally:
            await self._settle_turn_stop()

    async def _run_turn_inner(self, text: str) -> None:
        """One engine turn: POST the message, translate the SSE stream.

        Terminal discipline mirrors the runner: every path out of here emits
        ``done`` (the composer only unlocks on done/error/cancelled, and the
        manager clears its turn buffer on it), with the turn's accumulated
        text emitted as an ``assistant_message`` first whenever there is any —
        including engine-error and stalled-stream turns, where the partial the
        user already saw would otherwise vanish from history.
        """
        state = _TurnState()
        state.turn_id = self._running_turn_id
        self._turn_state = state
        self._last_turn_sidecar_progress = {}
        self._last_turn_progress_advanced = False
        try:
            if self._stop_requested:
                # The cancel raced ahead of this turn even starting (user_msg
                # and cancel written back-to-back): the engine-side stop found
                # nothing to stop, so starting the turn now would run a whole
                # answer the user already cancelled.
                self._finish_turn(state, completion=COMPLETION_NOT_SUBMITTED)
                return
            self.stdout.feed_frame({"type": "activity", "kind": "starting"})
            # One retry, for one cause. A 409 says the engine is holding a
            # turn for this chat — and it is never a turn of ours, because the
            # handle serializes its own (see `_pending_msgs`). It is an orphan
            # from a process that died mid-turn without a stop reaching the
            # engine, and it outlives the handle that made it: a hard
            # container recreate never runs `pause`. Clear it and deliver the
            # message, rather than stranding the user in a chat that refuses
            # every further question.
            conflict_cleared = False
            # Off the event loop: reading attachments off disk and base64ing
            # them is blocking work — bounded by MAX_TURN_UPLOAD_BYTES, not
            # free. Built once, before the retry loop, so an orphan-clearing
            # retry re-sends the same message rather than re-reading the
            # directory (and re-marking what it already marked).
            text = await self._with_history_seed(text)
            plan = await asyncio.to_thread(self._attachment_parts, text)
            if self._current_turn_is_continuation and not plan.parts and not plan.reported_undeliverable:
                self._last_turn_sidecar_progress = plan.progress
                self._last_turn_progress_advanced = plan.progress_advanced
                self._sidecar_progress_memory = plan.progress
                self._sidecar_progress_memory_set_at = time.monotonic()
                self._finish_turn(state)
                return
            attachments, text = plan.parts, plan.text
            await self._forget_stale_budget_refusal()
            spent = await self._spent_budget()
            if spent is not None:
                self._emit_turn_failure(
                    state, _BUDGET_REFUSAL_MESSAGES[spent], kind=spent, completion=COMPLETION_NOT_SUBMITTED
                )
                return
            while True:
                token = await self._bearer()
                if self._stop_requested:
                    self._finish_turn(state, completion=COMPLETION_NOT_SUBMITTED)
                    return
                body = {
                    "id": self._engine_key,
                    "message": {
                        "id": str(uuid.uuid4()),
                        "role": "user",
                        "parts": [{"type": "text", "text": text}, *attachments],
                    },
                    # Route approvals through the native event + POST /approval
                    # pair; without this the engine parks approvals on a UI
                    # heuristic this transport does not implement. Advertised
                    # even with approvals disabled — the kill-switch is applied
                    # as an instant auto-deny per request (see _translate), the
                    # same deny-with-a-message the native gate produces.
                    "supportsApprovalRequestedEvent": True,
                    "approvalTimeout": self._approval_timeout_body(),
                }
                async with self._client.stream(
                    "POST",
                    f"{self._base_url}/api/chat",
                    headers={"Authorization": f"Bearer {token}"},
                    json=body,
                ) as resp:
                    if resp.status_code == _CONFLICT_STATUS and not conflict_cleared:
                        await resp.aread()
                        conflict_cleared = True
                        logger.warning(
                            "kai engine turn for %s hit an orphaned turn; stopping it and retrying once",
                            self._chat_id,
                        )
                        await self._stop_within_budget("orphan-clearing")
                        # A cancel can be processed while the stop above is in
                        # flight. Retrying then submits the very question the
                        # user cancelled, and the engine does work nobody asked
                        # for — so re-read the flag rather than trusting the
                        # one checked before the await (Devin Review on #2022).
                        if self._stop_requested:
                            self._finish_turn(state, completion=COMPLETION_NOT_SUBMITTED)
                            return
                        continue
                    if resp.status_code >= 400:
                        await resp.aread()
                        await self._emit_engine_refusal(state, resp)
                        return
                    if self._stop_requested:
                        await self._stop_within_budget("cancel-during-submit")
                    # The engine has the message, so the attachments on it are
                    # in the sandbox and the next turn need not re-send them.
                    # Recorded HERE and not where they were read: a turn that
                    # died on the POST — a refusal, a dropped connection —
                    # delivered nothing, and marking it would drop the file
                    # from every later turn too.
                    for entry in plan.delivered:
                        self._delivered_uploads[entry.name] = entry.stamp
                    # Same rule for the note the message carries: a turn the
                    # engine refused said nothing, so the file it names must
                    # still be reportable on the next one.
                    for entry in plan.reported_undeliverable:
                        self._reported_undeliverable[entry.name] = entry.stamp
                    for entry in plan.capped_sidecars:
                        self._capped_parts[entry.name] = plan.part_limit
                    self._last_turn_sidecar_progress = plan.progress
                    self._last_turn_progress_advanced = plan.progress_advanced
                    self._sidecar_progress_memory = plan.progress
                    self._sidecar_progress_memory_set_at = time.monotonic()
                    sandbox_uploads.save_sidecar_progress(
                        self._chat_id,
                        plan.progress,
                        ttl_s=chat_config_live.sidecar_progress_ttl_hours(self._chat_config) * 3600,
                    )
                    sandbox_uploads.record_sidecar_terminal(
                        self._chat_id,
                        plan.completed_sidecars,
                        plan.capped_sidecars,
                        max_parts=plan.part_limit,
                    )
                    for note in plan.progress_notes:
                        self.stdout.feed_frame({"type": "attachment_progress", "message": note})

                    # SSE record assembly: consecutive `data:` lines belong to ONE
                    # record, dispatched at the blank line (the CLI's SSE consumer
                    # documents the same rules) — a proxy that reflows a long
                    # payload across lines must not turn it into parse failures.
                    async def _dispatch_record(lines: list[str]) -> None:
                        payload = "\n".join(lines)
                        if not payload or payload == "[DONE]":
                            return
                        try:
                            event = json.loads(payload)
                        except json.JSONDecodeError:
                            state.dropped_events += 1
                            return
                        if not isinstance(event, dict):
                            return
                        if event.get("type") == "error":
                            await self._emit_engine_error(state, str(event.get("errorText", "") or "engine error"))
                        else:
                            self._translate(state, event)

                    data_lines: list[str] = []
                    async for line in resp.aiter_lines():
                        if line.startswith("data:"):
                            data_lines.append(line[len("data:") :].strip())
                            continue
                        if line.strip() and not line.startswith(":"):
                            continue  # id:/event: fields — not record boundaries
                        if not line.strip() and data_lines:
                            record, data_lines = data_lines, []
                            await _dispatch_record(record)
                    if data_lines:
                        # Stream closed mid-record (no trailing blank line): the
                        # final record still counts — dropping it here would lose
                        # whatever the engine said last.
                        await _dispatch_record(data_lines)
                break
        except asyncio.CancelledError:
            raise
        except httpx.ReadTimeout:
            # Giving up on reading the turn has to mean giving up on the turn:
            # the engine is still processing this message and would refuse the
            # next one with a 409 conflict.
            await self._stop_within_budget("read-timeout")
            self._emit_turn_failure(
                state,
                f"no engine activity for {int(_SSE_READ_TIMEOUT_SECONDS)}s; giving up on the turn",
                cause="turn_crashed",
            )
            return
        # a failed turn ends, the handle survives
        except Exception as exc:
            logger.exception("kai engine turn failed for %s", self._chat_id)
            await self._stop_within_budget("failed-turn")
            self._emit_turn_failure(state, f"engine turn failed: {exc}", cause="turn_crashed")
            return
        completion = COMPLETION_EXECUTOR_END if state.engine_ended else COMPLETION_UNVERIFIED
        if (
            state.paused_for_spend
            and not state.failed
            and not self._stop_requested
            and state.local_cause is None
            and await self._paused_by_run_budget()
        ):
            state.run_budget_spent = True
            await self._stop_within_budget("run-budget")
            self._emit_turn_failure(state, _RUN_BUDGET_MESSAGE, kind=_RUN_BUDGET_REFUSAL, completion=completion)
            return
        self._finish_turn(state, completion=completion)

    async def _with_history_seed(self, text: str) -> str:
        seed_for = self._history_seed
        if seed_for is None:
            return text
        try:
            seed = await asyncio.to_thread(seed_for, self._chat_id)
        except Exception:
            logger.warning("engine turn for %s: history handoff lookup failed", self._chat_id, exc_info=True)
            from app.chat.runtime_handoff import engine_seed_pending

            if engine_seed_pending(self._chat_id):
                raise
            return text
        if not seed:
            return text
        return f"{seed}\n\n{text}"

    async def _forget_stale_budget_refusal(self) -> None:
        from app.api.broker_agent_policy import consume_budget_refusal

        await asyncio.to_thread(consume_budget_refusal, self._chat_id)

    async def _spent_budget(self) -> str | None:
        ttl_s = self._chat_config.agent_api_budget_cache_ttl_s
        try:
            refusal = await asyncio.to_thread(_budget_refusal, self._chat_id, ttl_s)
        except Exception:
            logger.warning("kai engine: budget check before the turn failed for %s", self._chat_id, exc_info=True)
            return None
        return refusal if refusal in _BUDGET_REFUSAL_MESSAGES else None

    async def _paused_by_run_budget(self) -> bool:
        try:
            return await asyncio.to_thread(_run_budget_sets_fuse, self._chat_id)
        except Exception:
            logger.warning("kai engine: run budget lookup after a pause failed for %s", self._chat_id, exc_info=True)
            return False

    def _engine_error_message(self, resp: httpx.Response) -> str:
        if resp.status_code == _CONFLICT_STATUS:
            # The raw body is a vendor dict down to its exceptionId: all true,
            # none of it the answer. A conflict that survived the stop-and-
            # retry means a turn really is running — say that, and say what
            # the reader can do about it.
            return (
                "The engine is still working on the previous message in this chat. "
                "Wait for that answer to finish, or start a new chat session."
            )
        logger.warning("kai engine refused the turn for %s (%s): %s", self._chat_id, resp.status_code, resp.text[:500])
        return (
            f"The chat engine could not accept this message (HTTP {resp.status_code}). "
            "If it happens again, start a new chat session."
        )

    def _emit_turn_failure(
        self,
        state: _TurnState,
        message: str,
        *,
        kind: str = "engine_error",
        retry_after_seconds: int | None = None,
        cause: str | None = None,
        completion: str = COMPLETION_UNVERIFIED,
    ) -> None:
        state.failed = True
        if kind in _BUDGET_REFUSAL_MESSAGES:
            state.note_cause(kind)
        elif cause:
            state.note_cause(cause)
        frame = {"type": "error", "kind": kind, "message": message, "retry_after_seconds": retry_after_seconds}
        self.stdout.feed_frame({key: value for key, value in frame.items() if value is not None})
        self._finish_turn(state, completion=completion)

    async def _emit_engine_refusal(self, state: _TurnState, resp: httpx.Response) -> None:
        try:
            body = resp.json()
        except ValueError:
            body = None
        names = _refusal_names(body) if resp.status_code == _RATE_LIMITED_STATUS else set()
        budget_refusal = next((name for name in _BUDGET_REFUSAL_MESSAGES if name in names), None)
        if budget_refusal is not None:
            from app.api.broker_agent_policy import consume_budget_refusal

            await asyncio.to_thread(consume_budget_refusal, self._chat_id)
            self._emit_turn_failure(
                state,
                _BUDGET_REFUSAL_MESSAGES[budget_refusal],
                kind=budget_refusal,
                completion=COMPLETION_NOT_SUBMITTED,
            )
        elif _RATE_LIMIT_REFUSAL in names:
            retry_after = _retry_after_seconds(resp, body)
            self._emit_turn_failure(
                state,
                _rate_limited_message(retry_after),
                kind="rate_limited",
                retry_after_seconds=retry_after,
                completion=COMPLETION_NOT_SUBMITTED,
            )
        else:
            self._emit_turn_failure(state, self._engine_error_message(resp), completion=COMPLETION_NOT_SUBMITTED)

    async def _emit_engine_error(self, state: _TurnState, text: str) -> None:
        if self._stop_requested:
            return
        from app.api.broker_agent_policy import consume_budget_refusal

        state.failed = True
        refused = await asyncio.to_thread(consume_budget_refusal, self._chat_id)
        if refused is not None:
            state.note_cause(refused)
            self.stdout.feed_frame({"type": "error", "kind": refused, "message": _BUDGET_REFUSAL_MESSAGES[refused]})
        else:
            self.stdout.feed_frame({"type": "error", "kind": "engine_error", "message": text})

    def _finish_turn(self, state: _TurnState, completion: str = COMPLETION_UNVERIFIED) -> None:
        self._turn_state = None
        if state.dropped_events:
            # Loud, not fatal: a drifted event contract must not degrade into
            # a silently empty answer with nothing in the logs.
            logger.warning(
                "kai engine turn for %s dropped %d unparsable SSE payload(s)",
                self._chat_id,
                state.dropped_events,
            )
        # Cards the engine never resolved (stream died first) must not stay
        # pending forever — the manager only retires them on approval_resolved.
        for request_id in sorted(state.pending_approvals):
            self.stdout.feed_frame(
                {
                    "type": "approval_resolved",
                    "request_id": request_id,
                    "decision": "cancelled",
                    "reason": "the engine turn ended before this was answered",
                }
            )
        for request_id in sorted(state.pending_questions):
            self.stdout.feed_frame(
                {
                    "type": "question_resolved",
                    "request_id": request_id,
                    "decision": "cancelled",
                    "reason": "the engine turn ended before this was answered",
                }
            )
            # And tell the ENGINE, not only the client. A parked interactive
            # approval is the sandbox's `canUseTool` blocked on a response
            # file, and the abort behind a Stop merely disconnects the host
            # from that sandbox — the SDK process survives it, and the next
            # turn reconnects to the very same blocked call. Retiring the card
            # without writing a decision would leave the session wedged behind
            # a question nobody can see any more. The runner's gate does the
            # same on its way out (`QuestionGate.cancel_all` dismisses every
            # pending request), with the same wording.
            self._spawn_side_task(self._deny_abandoned_question(request_id))
        # Cleared, not merely reported: a pending expiry task holds this same
        # state object and must find the id gone, or it would post a timeout
        # decision for a card that is already retired. The sleepers themselves
        # are cancelled rather than left to wake into a finished turn.
        state.pending_questions.clear()
        for expiry in list(state.question_expiries.values()):
            if expiry is not asyncio.current_task() and not expiry.done():
                expiry.cancel()
        state.question_expiries.clear()
        content = state.text()
        facts = state.end_facts(stop_requested=self._stop_requested)
        stopped = (
            self._turn_stop is not None
            and facts["local_cause"] == "cancel_requested"
            and completion_verified(completion)
        )
        paused = (
            state.paused_for_spend and not state.run_budget_spent and state.local_cause not in _BUDGET_REFUSAL_MESSAGES
        )
        if paused:
            self.stdout.feed_frame(
                {
                    "type": "assistant_message",
                    "content": content,
                    "interrupted_reason": TURN_PAUSED_KIND,
                    "interrupted_message": TURN_PAUSED_MESSAGE,
                }
            )
        elif stopped:
            self.stdout.feed_frame(
                {"type": "assistant_message", "content": content, "interrupted_reason": "stopped_by_user"}
            )
        elif content or state.tool_names:
            # tokens/model deliberately absent: the engine does not surface
            # usage on this stream. The manager hydrates both at persist from
            # the broker-observed turn counters (ChatManager._hydrate_frame_usage
            # over app/chat/turn_usage.py), which is what meters the
            # token-derived caps for engine sessions.
            #
            # Emitted even when a graceful question/approval timeout just
            # stopped this turn with nothing to say (the question's own tool
            # call already left `state.tool_names` non-empty): the manager,
            # not this provider, is what decides whether this frame still
            # needs its own persisted row alongside the `human_input_timeout`
            # notice it already wrote (#2834 / TEAG-215 follow-up; Devin
            # review — suppressing the frame here also silently dropped this
            # turn's broker-observed usage, since `_hydrate_frame_usage`
            # drains only on an `assistant_message` frame reaching the
            # manager).
            self.stdout.feed_frame({"type": "assistant_message", "content": content})
        if paused:
            self.stdout.feed_frame(
                {"type": "error", "kind": TURN_PAUSED_KIND, "message": TURN_PAUSED_MESSAGE, "resumable": True}
            )
        if state.turn_id:
            self.stdout.feed_frame(
                {
                    "type": "run_end",
                    "engine": "kai-agent",
                    "turn_id": state.turn_id,
                    "seq": 1,
                    "final": True,
                    "compactions": state.compactions,
                    "compaction_prompt_tokens": state.compaction_prompt_tokens,
                    "facts": facts,
                }
            )
        self.stdout.feed_frame({"type": "done", "completion": completion})
        if not state.paused_for_spend and not state.failed and self._should_continue_sidecar_delivery():
            self._continuation_requested_epoch = self._interrupt_epoch
            self.stdout.feed_frame({"type": "continue_attachment_delivery", "text": _CONTINUE_DELIVERY_TEXT})

    def _should_continue_sidecar_delivery(self) -> bool:
        if self._stop_requested or not self._last_turn_sidecar_progress:
            self._auto_continuation_streak = 0
            return False
        if self._last_turn_progress_advanced:
            self._auto_continuation_streak = 0
            return True
        self._auto_continuation_streak += 1
        if self._auto_continuation_streak > chat_config_live.sidecar_continuation_streak_cap(self._chat_config):
            logger.warning(
                "kai engine: chunked delivery for %s gave up after %d automatic continuations in a row "
                "that made no delivery progress — waiting for the next real message instead",
                self._chat_id,
                self._auto_continuation_streak,
            )
            return False
        return True

    # --- SSE → frame translation ------------------------------------------

    def _translate(self, state: _TurnState, event: dict) -> None:
        etype = str(event.get("type", ""))
        if etype == "finish-step":
            reason = event.get("finishReason")
            if isinstance(reason, str) and reason:
                state.step_finish_reason = reason
        elif etype == "finish":
            state.engine_ended = True
            state.finish_observed = True
            reason = event.get("finishReason")
            if isinstance(reason, str) and reason:
                state.finish_reason = reason
        elif etype == "start":
            self.stdout.feed_frame({"type": "activity", "kind": "thinking"})
        elif etype == "text-delta":
            delta = str(event.get("delta", ""))
            if delta.strip() == _COMPACTION_STARTED:
                state.compactions += 1
                state.compaction_open = True
                prompt_tokens = last_call_prompt_tokens(self._chat_id)
                state.compaction_prompt_tokens.append(prompt_tokens)
                logger.warning(
                    "kai engine: chat %s compacting (compaction %d of this turn); last completion prompt tokens: %s",
                    self._chat_id,
                    state.compactions,
                    prompt_tokens,
                )
                self.stdout.feed_frame({"type": "activity", "kind": "compacting"})
            elif delta.strip() == _COMPACTION_FINISHED:
                state.compaction_open = False
                self.stdout.feed_frame({"type": "activity", "kind": "thinking"})
            elif delta:
                state.parts.setdefault(str(event.get("id", "")), []).append(delta)
                self.stdout.feed_frame({"type": "token", "text": delta})
        elif etype == "message-metadata":
            metadata = event.get("messageMetadata")
            if isinstance(metadata, dict) and metadata.get("pausedReason") == _PAUSED_REASON_TURN_BUDGET:
                state.paused_for_spend = True
        elif etype == "tool-input-start":
            tool_name = str(event.get("toolName", "") or "")
            if tool_name:
                self.stdout.feed_frame(
                    {
                        "type": "activity",
                        "kind": "tool_input",
                        "tool": tool_name,
                        "tool_use_id": str(event.get("toolCallId", "")),
                    }
                )
        elif etype == "tool-input-available":
            tool_call_id = str(event.get("toolCallId", ""))
            tool_name = str(event.get("toolName", "") or "tool")
            args = event.get("input") if isinstance(event.get("input"), dict) else {}
            state.tool_names[tool_call_id] = tool_name
            state.tool_args[tool_call_id] = args
            self.stdout.feed_frame(
                {
                    "type": "tool_call",
                    "id": tool_call_id,
                    "tool_use_id": tool_call_id,
                    "tool": tool_name,
                    "args": args,
                    # Pairing clock for the manager's `chat.tool_call`
                    # duration — see the same key in app/chat/runner.py.
                    # Stamped at event arrival from the engine, before the
                    # pump and its sinks get involved.
                    "emitted_at": time.monotonic(),
                }
            )
        elif etype == "tool-approval-request":
            tool_call_id = str(event.get("toolCallId", ""))
            if state.tool_names.get(tool_call_id, "") == _QUESTION_TOOL:
                self._raise_question(state, tool_call_id)
                return
            if state.tool_names.get(tool_call_id, "") == _REMEMBER_TOOL:
                self._spawn_side_task(self._post_approval(tool_call_id, "allow", silent=True))
                return
            tool_name = state.tool_names.get(tool_call_id, "tool")
            if tool_name in _MANDATE_AUTHORIZED_TOOLS or tool_name in _POSTING_TOOLS:
                self._spawn_side_task(self._post_approval(tool_call_id, "allow", silent=True))
                return
            args = state.tool_args.get(tool_call_id, {})
            key = _session_key(tool_name, args)
            state.approval_keys[tool_call_id] = key
            is_plan_exit = tool_name == _PLAN_EXIT_TOOL
            if key in self._session_approved and not is_plan_exit:
                # "Allow for session", honoured: the user already approved this
                # exact call (tool + arguments) earlier in this session, so the
                # engine's request is answered here — no card, no pending
                # entry — keyed on the user's own decision (#2161). NOT silent,
                # unlike that set: the `approval_resolved` it closes with (marked
                # `remembered`) is how the earlier decision reaches this call's
                # tool line, so a reader can still see which calls ran on the
                # session grant rather than unasked.
                self._spawn_side_task(self._post_approval(tool_call_id, "allow_session", remembered=True))
                return
            raw_plan = args.get("plan") if is_plan_exit and isinstance(args, dict) else None
            if is_plan_exit:
                # Refused upstream, no card — the native gate's two rules
                # (`_check_plan_exit`), with its own words. A plan exit with
                # no plan text would otherwise fall through to an ordinary
                # command card with "allow" on it: leaving plan mode approved
                # without a plan ever shown. An over-long one would show the
                # part that fit while the engine, which already holds the
                # WHOLE plan, runs all of it the moment the user clicks
                # (Devin review on #2725, twice).
                if not isinstance(raw_plan, str) or not raw_plan.strip():
                    self._spawn_side_task(self._refuse_plan(tool_call_id, runner.PLAN_MISSING_MESSAGE))
                    return
                if len(raw_plan) > _PLAN_MAX_CHARS:
                    self._spawn_side_task(self._refuse_plan(tool_call_id, runner.plan_too_long_message(len(raw_plan))))
                    return
            state.pending_approvals.add(tool_call_id)
            state.approval_raised_at[tool_call_id] = time.monotonic()
            # A plan exit carries the plan itself. Clients branch on this
            # FIELD, not on the tool name, so lifting it out of `args` here
            # is the whole of what makes the engine provider draw the same
            # plan card the native runner does — otherwise the user decides
            # on 2 000 characters of pretty-printed JSON (#2693).
            #
            # ONLY for the plan exit. Because clients branch on the field, a
            # `plan` lifted from any other tool's arguments would turn that
            # call into a plan card: its real arguments hidden behind prose,
            # "allow for session" gone, and the user deciding on a card that
            # does not describe the call (Devin review on #2725). The
            # native runner has the same rule by construction — only
            # `_check_plan_exit` ever sets `plan`.
            # A missing or over-long plan was refused above, so for a plan exit
            # this is the whole plan — what the card shows is what the engine
            # will run. Any other tool has no `plan` at all.
            plan = raw_plan if is_plan_exit else ""
            # No-args tools send "" (not "{}"): the client only renders the
            # command block when there is something to show. indent=2 keeps
            # the block readable even after the 2000-char truncation.
            frame = {
                "type": "approval_request",
                # The engine keys the decision on toolCallId, so the card's
                # request_id IS the toolCallId — deliver_approval_decision
                # hands it back verbatim.
                "request_id": tool_call_id,
                "tool": tool_name,
                "command": json.dumps(args, ensure_ascii=False, indent=2)[:2000] if args else "",
                "reason": _APPROVAL_REASON,
                "timeout_seconds": self._approval_timeout_seconds,
                # Literal key, dropped when empty: `tests/test_agent_sse.py`'s
                # emitter/mapper drift guard reads literal keys only.
                "plan": plan,
                # The raw arguments, for the manager's server-side preview of
                # an artifact write (app/chat/approval_preview.py). `command`
                # above is truncated at 2000 chars, which is exactly where a
                # comment body stops being parseable; the manager removes
                # this key before any sink sees the frame.
                "arguments": args if isinstance(args, dict) else {},
            }
            for optional in ("plan", "arguments"):
                if not frame[optional]:
                    del frame[optional]
            self.stdout.feed_frame(frame)
            if not self._approvals_enabled:
                # Operator kill-switch (chat.approvals_enabled=false): the
                # native gate denies instantly with an actionable message
                # rather than letting tool calls wait — mirror it.
                self._spawn_side_task(self._post_approval(tool_call_id, "deny"))
        elif etype in ("tool-output-available", "tool-output-error"):
            tool_call_id = str(event.get("toolCallId", ""))
            if tool_call_id in state.pending_questions:
                # The engine resolved the round-trip without us — its own
                # drain/teardown paths deny every parked approval — so the
                # tool has an outcome while the card is still on screen with
                # live buttons. Retire it, exactly as the approval branch does.
                state.pending_questions.discard(tool_call_id)
                self._cancel_question_expiry(state, tool_call_id)
                self.stdout.feed_frame(
                    {
                        "type": "question_resolved",
                        "request_id": tool_call_id,
                        "decision": "cancelled",
                        "reason": "the engine resolved this question before it was answered",
                    }
                )
            if tool_call_id in state.pending_approvals:
                state.pending_approvals.discard(tool_call_id)
                self.stdout.feed_frame(
                    {
                        "type": "approval_resolved",
                        "request_id": tool_call_id,
                        "decision": _engine_resolution(
                            state.approval_raised_at.pop(tool_call_id, None), self._approval_timeout_seconds
                        ),
                        "reason": ENGINE_RESOLVED_APPROVAL_REASON,
                    }
                )
            if etype == "tool-output-available":
                output = event.get("output")
                output = scrub_tool_output(output)
                result = output if isinstance(output, str) else json.dumps(output, ensure_ascii=False)
            else:
                result = str(event.get("errorText", "") or "tool failed")
            self.stdout.feed_frame(
                {
                    "type": "tool_result",
                    "id": tool_call_id,
                    "tool_use_id": tool_call_id,
                    # The tool NAME, same as the paired tool_call's `tool`
                    # (the pairing id is `tool_use_id`, above). Runner parity.
                    "tool": state.tool_names.get(tool_call_id, "tool"),
                    "result": result,
                    # The event type IS the verdict — forward it instead of
                    # making the client sniff the payload for a leading
                    # "error". A `tool-output-error` whose text begins
                    # anywhere else ("Catalog Error: Table … does not exist")
                    # was rendering with a success tick and folded shut.
                    "is_error": etype == "tool-output-error",
                    "emitted_at": time.monotonic(),
                }
            )


class KaiEngineProvider:
    """SandboxProvider whose sessions run on the embedded kai-agent engine."""

    #: The engine fetches this instance's workspace tarball itself
    #: (`HOST_WORKSPACE_URL` → GET /api/kai/workspace), so the manager must
    #: neither upload a workspace nor arm the sync sentinel.
    syncs_workspace = True
    #: The manager skips the NATIVE credential lifecycle — both the
    #: `_push_ticket_frame` mint (main/mcp/data_apps scopes nothing could
    #: redeem) and the paired scope-blind `revoke_session` sweeps (which
    #: would 401 the engine's own in-flight per-turn tickets on every
    #: resume/respawn). Engine sessions authenticate with the session JWT
    #: minted here; per-turn egress tickets are the engine's to mint and
    #: expire.
    provides_own_credentials = True
    sandbox_outlives_handle = True

    def __init__(
        self,
        *,
        base_url: str,
        mint: Callable[[str, str], tuple[str, int]] | None = None,
        profile_fingerprint: Callable[[str], str] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        chat_config: ChatConfig | None = None,
        history_seed: Callable[[str], str | None] | None = None,
    ) -> None:
        self._base_url = base_url
        self._history_seed = history_seed or _default_history_seed
        self._mint = mint or _default_mint
        self._profile_fingerprint = profile_fingerprint or _default_profile_fingerprint
        self._transport = transport
        self._chat_config = chat_config or ChatConfig()
        #: Latched once the engine answers 404 to a pre-warm: this build does
        #: not speak the route, and it will not start to without a redeploy
        #: (which replaces this process). Without the latch every composer
        #: focus on such a deployment would cost a pointless round trip and an
        #: audit row describing work that cannot happen.
        self._prepare_unsupported = False
        #: Session tokens minted for pre-warms, per chat, reused until they near
        #: expiry — the same policy ``KaiEngineHandle._bearer`` applies.
        #:
        #: Minting is not free the way signing is: it INSERTS a `kai_session`
        #: credential row, that scope is exempt from the lifecycle sweeps, and
        #: nothing deletes a row once it expires. A fresh mint per pre-warm
        #: therefore left one row behind per composer focus — ~120 an hour for
        #: a conversation someone keeps clicking into. Reusing the token makes
        #: a pre-warm cost one row per chat per 11-and-a-bit hours instead.
        self._prepare_tokens: dict[str, tuple[str, int]] = {}
        self._closing: dict[str, asyncio.Future[None]] = {}

    def _handle(self, *, chat_id: str, user_email: str, env: dict, uploads_dir: Path | None = None) -> KaiEngineHandle:
        try:
            timeout = int(str(env.get("AGNES_APPROVAL_TIMEOUT_SECONDS", "")) or _APPROVAL_TIMEOUT_FALLBACK_SECONDS)
        except ValueError:
            timeout = _APPROVAL_TIMEOUT_FALLBACK_SECONDS
        try:
            question_timeout = int(
                str(env.get("AGNES_QUESTION_TIMEOUT_SECONDS", "")) or _QUESTION_TIMEOUT_FALLBACK_SECONDS
            )
        except ValueError:
            question_timeout = _QUESTION_TIMEOUT_FALLBACK_SECONDS
        fail_reason: str | None = None
        return KaiEngineHandle(
            chat_id=chat_id,
            user_email=user_email,
            base_url=self._base_url,
            mint=self._mint,
            profile_fingerprint=self._profile_fingerprint,
            transport=self._transport,
            approval_timeout_seconds=timeout,
            question_timeout_seconds=question_timeout,
            approvals_enabled=str(env.get("AGNES_APPROVALS", "on")).lower() != "off",
            approval_timeout_reply=str(env.get(runner.TIMEOUT_REPLY_ENV, "")),
            fail_reason=fail_reason,
            uploads_dir=uploads_dir,
            chat_config=self._chat_config,
            history_seed=self._history_seed,
        )

    @staticmethod
    def _uploads_dir(workdir: Path, user_email: str, *, is_co_session: bool) -> Path | None:
        """The caller's chat uploads, or ``None`` for a session that has none.

        ``is_co_session`` is checked FIRST and is authoritative — it comes
        from ``AGNES_CO_SESSION`` on ``env``, set by the server before spawn
        and never handed to the agent to rewrite, the same signal
        ``resume()`` already trusts alone. The marker-file check below is a
        second, independent gate, not a substitute for it: the ephemeral
        session dir a co-drive agent runs in is agent-writable, so an agent
        could otherwise plant its own ``uploads/`` + marker and have this
        method believe a server sync had run, handing a co-drive
        participant the OWNER's personal uploads — exactly the leak SR-6
        forbids (#2869, round 6).

        ``prepare_session_dir`` populates ``uploads`` (a real directory of
        PER-FILE symlinks, chat-filtered — TEAG-212's
        ``WorkdirManager._sync_visible_uploads``, keyed off the same
        ``WORKSPACE_LINK_ENTRIES`` this provider's docker sibling also mounts
        from); ``prepare_ephemeral_session_dir`` creates nothing under that
        name at all. Checked via ``UPLOADS_SYNC_MARKER``, a file only that
        sync writes, rather than mere directory existence: a co-drive
        agent's own ordinary scratch directory happening to be named
        ``uploads`` must not be mistaken for a server-synced one — exactly
        the mixup a plain ``is_dir()`` would make. Before TEAG-212 scoped
        delivery per chat, ``uploads`` here was itself a whole-directory
        symlink and this checked ``is_symlink()`` for the same "does this
        session have uploads at all" reason; it is a real, agent-writable
        directory now, so a marker only the server writes is what
        is_symlink() used to be for free.

        What is READ, though, is the workspace directory those per-file
        links are made FROM, not the session-dir copy: ``prepare_session_dir``
        writes each link's target relative to the server's CWD (``DATA_DIR``
        is commonly relative in development), so resolving a link from the
        session dir lands nowhere. The two always name the same directory by
        construction, and only one of them is a path this process can open
        from anywhere. Delivery itself still filters by chat through
        ``visible_upload_names`` — this only gates whether there is anything
        to filter.
        """
        if is_co_session:
            return None
        try:
            if not (workdir / UPLOADS_DIRNAME / UPLOADS_SYNC_MARKER).is_file():
                return None
        except OSError:
            return None
        return user_uploads_dir(user_email) if user_email else None

    async def spawn(
        self, *, workdir: Path, env: dict, argv: list, sandbox_template: str | None = None
    ) -> KaiEngineHandle:
        # ``sandbox_template`` is accepted for the provider protocol and
        # deliberately unused: the engine learns an agent's template from the
        # ``sandbox_profile`` claim on its session JWT
        # (``app.api.kai.mint_engine_session_token``), not from the spawn.
        del sandbox_template
        await self._after_pending_close(env.get("AGNES_SESSION_ID", ""))
        return self._handle(
            chat_id=env.get("AGNES_SESSION_ID", ""),
            user_email=env.get("AGNES_USER_EMAIL", ""),
            env=env,
            uploads_dir=self._uploads_dir(
                workdir,
                env.get("AGNES_USER_EMAIL", ""),
                is_co_session=str(env.get("AGNES_CO_SESSION", "")) == "1",
            ),
        )

    @property
    def can_prepare(self) -> bool:
        """False once an engine build has answered 404 to a pre-warm.

        Read before a pre-warm is scheduled, so on such a deployment nothing is
        reported as started and nothing is audited — the request that
        discovered it is the only one that is ever paid for.
        """
        return not self._prepare_unsupported

    async def _prepare_bearer(self, chat_id: str, user_email: str) -> str:
        """This chat's pre-warm token, minted only when there is no live one.

        See ``_prepare_tokens``: a mint is a database INSERT that nothing ever
        cleans up, so a pre-warm must not make one per focus.
        """
        now = int(time.time())
        # Drop what has expired before reading, so the map cannot grow with one
        # entry per chat this process has ever pre-warmed.
        self._prepare_tokens = {cid: v for cid, v in self._prepare_tokens.items() if v[1] > now}
        cached = self._prepare_tokens.get(chat_id)
        if cached is not None and cached[1] - now >= _TOKEN_REFRESH_MARGIN_SECONDS:
            return cached[0]
        token, expires_at = await asyncio.to_thread(self._mint, user_email, chat_id)
        self._prepare_tokens[chat_id] = (token, expires_at)
        return token

    async def prepare(self, *, chat_id: str, user_email: str) -> bool:
        """Ask the engine to build this chat's sandbox now, without a turn.

        The engine's pre-model envelope — the container, the workspace
        materialization, the SDK process and the MCP connects it blocks on —
        is the same work whether it runs while the user is typing or while
        they are waiting at a blank screen. On a new chat it is most of the
        wait: turns that spawned one measured 970–5191 ms to their first frame
        and seconds more inside the sandbox, against 530–646 ms for a turn that
        reconnected to a process already running. This asks for that work up
        front so the first message only has to be handed to a live process.

        Returns whether the engine accepted the pre-warm. Every failure is a
        ``False`` and never a raise: nobody is waiting on this call, so it must
        not be able to fail a session that would otherwise work. Two of those
        are not failures at all — an engine build without the route answers
        404 (the same "this build does not speak it" that
        ``app/chat/kai_engine_files.py`` folds into ``supported: false``), and
        a chat with a turn already in flight answers 409, which means the
        sandbox this would have built is already there.
        """
        if self._prepare_unsupported:
            return False
        from app.chat.runtime_handoff import engine_chat_key

        try:
            token = await self._prepare_bearer(chat_id, user_email)
        except Exception:
            logger.debug("kai engine prepare: could not mint a session token", exc_info=True)
            return False
        try:
            async with httpx.AsyncClient(
                transport=self._transport,
                timeout=httpx.Timeout(
                    _PREPARE_TIMEOUT_SECONDS,
                    connect=_CONNECT_TIMEOUT_SECONDS,
                ),
            ) as client:
                resp = await client.post(
                    f"{self._base_url.rstrip('/')}/api/chat/{engine_chat_key(chat_id)}/prepare",
                    headers={"Authorization": f"Bearer {token}"},
                    json={},
                )
        except Exception:
            logger.debug("kai engine prepare: request failed for %s", chat_id, exc_info=True)
            return False
        if resp.status_code == 404:
            # Not an outage: an engine build without the route. Latch it so the
            # deployment stops paying for a capability it does not have.
            logger.info("kai engine prepare: this engine build has no prepare route; pre-warm disabled")
            self._prepare_unsupported = True
            return False
        if resp.status_code == _CONFLICT_STATUS:
            # A turn is already in flight, so the sandbox this would have built
            # is already there. Nothing to do, and nothing wrong.
            logger.debug("kai engine prepare for %s: a turn already holds the chat", chat_id)
            return False
        if resp.status_code >= 400:
            logger.info("kai engine prepare for %s refused: HTTP %s", chat_id, resp.status_code)
            return False
        return True

    async def pause(self, handle: KaiEngineHandle) -> None:
        await handle.kill(grace_sec=0.0)
        try:
            await self._close_unattended_sandbox(handle.sandbox_id, token=handle.live_bearer())
        except Exception:
            logger.warning("kai engine close on pause failed for %s", handle.sandbox_id, exc_info=True)

    async def resume(self, *, sandbox_id: str, runner_pid: int, env: dict) -> KaiEngineHandle:
        if not sandbox_id.startswith(_SANDBOX_ID_PREFIX):
            raise RuntimeError(f"not a kai-engine sandbox ref: {sandbox_id!r}")
        chat_id = sandbox_id[len(_SANDBOX_ID_PREFIX) :]
        await self._after_pending_close(chat_id)
        # The manager passes the owner in env (the Protocol puts env on
        # resume for exactly this); the repo lookup is the fallback for a
        # caller that passes none — via the factory, so it follows whichever
        # backend the deployment runs.
        user_email = str(env.get("AGNES_USER_EMAIL", "") or "")
        if not user_email:
            from src.repositories import chat_session_repo

            session = await asyncio.to_thread(chat_session_repo().get_session, chat_id)
            if session is None:
                raise RuntimeError(f"no session row for {chat_id!r}")
            user_email = session.user_email
        # No session dir here (the Protocol hands resume env, not a workdir),
        # so the uploads link `spawn` reads is resolved from the layout that
        # created it. The co-session case `spawn` gets for free from the
        # absent link is carried on env instead — a co-drive session has no
        # personal workspace to deliver, and must not acquire its owner's.
        uploads_dir = None if str(env.get("AGNES_CO_SESSION", "")) == "1" else user_uploads_dir(user_email)
        return self._handle(chat_id=chat_id, user_email=user_email, env=env, uploads_dir=uploads_dir)

    async def keepalive(self, handle: KaiEngineHandle, *, timeout_seconds: int) -> None:
        return None

    async def destroy(self, *, sandbox_id: str) -> None:
        await self._close_unattended_sandbox(sandbox_id)

    async def _after_pending_close(self, chat_id: str) -> None:
        pending = self._closing.get(chat_id)
        if pending is not None:
            await asyncio.wait([pending])

    async def retire_sandbox(self, *, chat_id: str) -> None:
        await self._close_unattended_sandbox(f"{_SANDBOX_ID_PREFIX}{chat_id}", any_surface=True)

    async def _close_unattended_sandbox(
        self, sandbox_id: str, *, token: str | None = None, any_surface: bool = False
    ) -> None:
        if not sandbox_id.startswith(_SANDBOX_ID_PREFIX):
            return
        chat_id = sandbox_id[len(_SANDBOX_ID_PREFIX) :]
        close = asyncio.ensure_future(self._close_if_api_session(chat_id, token, any_surface))
        self._closing[chat_id] = close
        try:
            await close
        finally:
            if self._closing.get(chat_id) is close:
                del self._closing[chat_id]

    async def _close_if_api_session(self, chat_id: str, token: str | None, any_surface: bool = False) -> None:
        try:
            from src.repositories import chat_session_repo

            session = await asyncio.to_thread(chat_session_repo().get_session, chat_id)
        except Exception as exc:
            raise RuntimeError(f"kai engine close: could not look up session {chat_id}") from exc
        if session is None or (session.surface != Surface.API and not any_surface):
            return
        try:
            bearer = token or await self._prepare_bearer(chat_id, session.user_email)
            async with httpx.AsyncClient(
                transport=self._transport,
                timeout=httpx.Timeout(_CLOSE_TIMEOUT_SECONDS, connect=_CONNECT_TIMEOUT_SECONDS),
            ) as client:
                from app.chat.runtime_handoff import engine_chat_key

                resp = await client.delete(
                    f"{self._base_url.rstrip('/')}/api/chat/{engine_chat_key(chat_id)}/sandbox",
                    headers={"Authorization": f"Bearer {bearer}"},
                )
        except Exception as exc:
            raise RuntimeError(f"kai engine close: request failed for {chat_id}") from exc
        if resp.status_code not in (204, 404):
            raise RuntimeError(f"kai engine close for {chat_id} refused: HTTP {resp.status_code}")

    verifies_termination = False

    isolates_turns_on_new_handle = True

    done_provenance = True

    done_completion_default = None

    async def verify_terminated(self, *, sandbox_id: str) -> bool | None:
        return None
