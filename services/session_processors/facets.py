"""Analyst-corpus driver — facet extraction over Claude Code session JSONL.

A ``SessionProcessor`` on the existing session-pipeline framework, so it
inherits the per-``(processor, session_file)`` state row, content-hash
idempotency, ``version``-bump backfill and scheduler cadence unchanged. The
only thing this module owns is the JSONL -> ``ConversationRecord`` mapping;
every facet decision lives in ``src/session_analysis``, shared with the chat
driver.

Two caches sit in front of the LLM and they answer different questions. The
framework's own file-hash state answers "did this FILE change"; the
``conversation_end`` check here answers "did this CONVERSATION change". Both
are needed: a resumed session rewrites the file without necessarily adding a
turn, and the expensive call is worth skipping in that case.
"""

from __future__ import annotations

import logging
import re
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb

from connectors.llm.base import StructuredExtractor
from connectors.llm.exceptions import LLMTimeoutError
from services.session_pipeline.contract import TICK_DEADLINE, ProcessorResult
from services.session_pipeline.lib import (
    CONVERSATION_TURN_TYPES,
    INJECTED_PROMPT_PREFIXES,
    LEADING_SYSTEM_REMINDERS,
    parse_jsonl,
    thread_id_of,
)
from services.session_processors.telemetry_merge import held_by_another_owner, marked_private, store_owns_file
from src.corporate_memory.capture import (
    CaptureStatus,
    analyst_mark_held,
    capture_memory_signals,
    pending_captures,
    retry_capture,
)
from src.corporate_memory.llm_client import build_memory_extractor, configured_memory_model
from src.repositories import session_classification_repo
from src.session_analysis.extract import FacetExtractionError, Facets, extract_facets, provider_refusal
from src.session_analysis.llm_model import extractor_model
from src.session_analysis.prompt import render_transcript
from src.session_analysis.record import (
    PROMPT_VERSION,
    ConversationRecord,
    Message,
    ToolResult,
    already_extracted,
    facets_prompt_version,
    tool_text,
)
from src.session_analysis.sensitivity import NORMAL, SensitivityConfig, decide

logger = logging.getLogger(__name__)

#: Non-conversational JSONL event types that must never become a `Message`.
#: Canonical copy lives in `services/session_processors/usage_lib.py`
#: (`_SKIP_TYPES`) — defined again here rather than imported so this module
#: doesn't take on usage_lib's unrelated `src.repositories` import for one
#: frozenset. Keep the two lists in sync; both describe the same JSONL wire
#: format.
#: Filename prefix the runner gives exported CHAT sessions. Same constant
#: as `services/session_processors/usage.py::_CHAT_SESSION_PREFIX`.
_CHAT_SESSION_PREFIX = "chat-"

#: Legacy top-level tool-result event type (see `usage_lib.py`). Newer
#: sessions carry the same information as an inline `tool_result` block.
_LEGACY_TOOL_RESULT_TYPE = "tool_use_result"

_SKIP_TYPES = frozenset({"system", "summary", "file-history-snapshot", "queue-operation", "progress"})

_MESSAGE_TYPES = CONVERSATION_TURN_TYPES | {_LEGACY_TOOL_RESULT_TYPE}

_ATTACHMENT_TYPE = "attachment"
_QUEUED_ATTACHMENT = "queued_command"
_PEER_WRAPPER = re.compile(r"</?(?:cross-session-message|agent-message)\b[^>]*>")
PEER_ROLE = "other_session"

#: Upper bound on one ``extract_facets`` call's wall clock, passed as
#: ``timeout_s``. Inside a budgeted runner tick the call gets what is LEFT of
#: the tick (``TICK_DEADLINE``) if that is smaller, so the last session of a
#: tick cannot run two minutes past it; outside a budgeted tick (the one-shot
#: path) this cap is the only lever. Matches
#: ``src.anonymization_ner.DEFAULT_TIMEOUT_S``, the existing convention for
#: an LLM call with no caller-side deadline of its own.
_LLM_CALL_TIMEOUT_S = 120.0

#: Below this much remaining tick budget the call is not started at all: the
#: runner is about to stop visiting candidates anyway, and a five-second LLM
#: call is a paid failure, not an answer. The raise leaves the session
#: unprocessed, so the next tick picks it up first thing.
_MIN_CALL_TIMEOUT_S = 5.0


def _call_budget() -> float:
    deadline = TICK_DEADLINE.get()
    if deadline is None:
        return _LLM_CALL_TIMEOUT_S
    remaining = deadline - time.monotonic()
    if remaining < _MIN_CALL_TIMEOUT_S:
        raise LLMTimeoutError(
            f"facets: {remaining:.1f}s of the tick budget left, below the {_MIN_CALL_TIMEOUT_S:.0f}s floor; "
            "the session is retried next tick"
        )
    return min(_LLM_CALL_TIMEOUT_S, remaining)


def _capture_deadline() -> float:
    tick_deadline = TICK_DEADLINE.get()
    if tick_deadline is not None:
        return tick_deadline
    return time.monotonic() + _LLM_CALL_TIMEOUT_S


class MemoryCaptureIncomplete(RuntimeError):
    pass


def _guarded_capture(thread_id: str, capture: Callable[[], CaptureStatus]) -> CaptureStatus:
    try:
        return capture()
    except Exception:
        logger.exception("memory-signals: could not record the capture for analyst/%s", thread_id)
        return CaptureStatus.PENDING


def _settle_capture(thread_id: str, status: CaptureStatus | None) -> None:
    if status is CaptureStatus.PENDING:
        raise MemoryCaptureIncomplete(
            f"memory signals for analyst/{thread_id} are incomplete; the session is retried next tick"
        )


def _pending_refs(thread_id: str, conversation_end: Any) -> list[dict[str, Any]] | None:
    try:
        pending = pending_captures("analyst", [thread_id]).get(thread_id)
    except Exception as exc:
        logger.exception("memory-signals: could not read capture state for analyst/%s", thread_id)
        raise MemoryCaptureIncomplete(f"capture state for analyst/{thread_id} is unreadable") from exc
    if pending is None or pending[0] != conversation_end:
        return None
    return pending[1]


def _content_text(content: Any) -> str:
    """Flatten Claude Code's content shapes to text.

    ``content`` is a string on user turns and a list of typed blocks on
    assistant turns. Non-text blocks (tool_use, thinking) contribute nothing
    to the transcript the model classifies.
    """
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                parts.append(str(block.get("text", "")))
            elif isinstance(block, str):
                parts.append(block)
        return "\n".join(parts)
    return ""


def _queued_message(attachment: Any) -> Message | None:
    if not isinstance(attachment, dict) or attachment.get("type") != _QUEUED_ATTACHMENT:
        return None
    if attachment.get("commandMode") != "prompt":
        return None
    text = _content_text(attachment.get("prompt")).strip()
    origin = attachment.get("origin")
    kind = origin.get("kind") if isinstance(origin, dict) else None
    if kind == "peer" or text.startswith("<cross-session-message"):
        body = _PEER_WRAPPER.sub("", text).strip()
        return Message(role=PEER_ROLE, content=body) if body else None
    text = LEADING_SYSTEM_REMINDERS.sub("", text).strip()
    if attachment.get("isMeta") or not text or text.startswith(INJECTED_PROMPT_PREFIXES):
        return None
    if kind == "human" or (kind is None and not text.startswith("<")):
        return Message(role="user", content=text)
    return None


def _tool_result(carrier: dict, tool_use_id: str, names: dict[str, str], inputs: dict[str, str]) -> ToolResult:
    return ToolResult(
        tool_name=names.get(tool_use_id, "unknown"),
        output=_content_text(carrier.get("content")),
        input=inputs.get(tool_use_id, ""),
    )


def record_from_turns(turns: list[dict], thread_id: str, user_id: str | None = None) -> ConversationRecord:
    """Map parsed session JSONL onto the shared input contract."""
    from datetime import datetime

    messages: list[Message] = []
    tool_names: list[str] = []
    tool_errors = 0
    tool_names_by_id: dict[str, str] = {}
    tool_inputs_by_id: dict[str, str] = {}
    tool_results: list[ToolResult] = []
    errors_by_name: Counter[str] = Counter()
    user_turns = 0
    timestamps: list[datetime] = []
    model: str | None = None

    for turn in turns:
        # Claude Code session files interleave non-conversational events
        # (progress ticks, system banners, ...) with real messages. These
        # never become a `Message` — including one never reached this far
        # before, `message_count` and `last_message_role` were arbitrary on
        # any real session, and reconcile.py's Rule 3 read whatever role a
        # `progress`/`system` event happened to fall back to.
        if str(turn.get("type") or "") in _SKIP_TYPES:
            continue

        raw_ts = turn.get("timestamp")
        if isinstance(raw_ts, str):
            try:
                timestamps.append(datetime.fromisoformat(raw_ts.replace("Z", "+00:00")))
            except ValueError:
                pass

        turn_type = turn.get("type")
        if turn_type == _ATTACHMENT_TYPE:
            queued = _queued_message(turn.get("attachment"))
            if queued is None:
                continue
            messages.append(queued)
            if queued.role == "user":
                user_turns += 1
            continue
        if turn_type is not None and str(turn_type) not in _MESSAGE_TYPES:
            continue

        # Older Claude Code JSONL stores a tool result as a TOP-LEVEL
        # `tool_use_result` event rather than an inline block in a user
        # message — `usage_lib.py` documents and handles both shapes. Without
        # this branch such an event became an empty message whose role was
        # the literal string "tool_use_result", so `last_message_role` never
        # equalled "tool" (Rule 3, abrupt termination, stayed dead on those
        # sessions) and its `is_error` flag was never counted.
        if str(turn.get("type") or "") == _LEGACY_TOOL_RESULT_TYPE:
            messages.append(Message(role="tool", content=""))
            tool_use_id = str(turn.get("tool_use_id") or turn.get("toolUseId") or "")
            tool_results.append(_tool_result(turn, tool_use_id, tool_names_by_id, tool_inputs_by_id))
            if turn.get("is_error"):
                tool_errors += 1
                errors_by_name[tool_names_by_id.get(tool_use_id, "unknown")] += 1
            continue

        msg = turn.get("message") or {}
        content = msg.get("content")
        content_blocks = content if isinstance(content, list) else []
        text = _content_text(content)
        raw_role = str(msg.get("role") or turn.get("type") or "")

        has_tool_result = any(
            isinstance(block, dict) and block.get("type") == "tool_result" for block in content_blocks
        )
        # Per this repo's documented JSONL shape, a tool_result block rides
        # INSIDE a user-role message — it is Claude Code reporting a tool's
        # output back, not the human typing. Tag that turn "tool" (matching
        # what deterministic.py's assistant_responded_after_last_tool checks
        # for) and keep it out of turn_count, so Rule 3 (abrupt termination)
        # and Rule 4 (long-engaged) see genuine back-and-forth rather than
        # tool volume. A message that ALSO carries real user text (the
        # shape allows it even if Claude Code itself doesn't produce it) is
        # still a genuine turn: the human typed something, so it counts as
        # "user" and that text stays in the transcript.
        #
        # There is deliberately no `role in {"tool", "tool_result"}` branch
        # beside this one: no shape this pipeline reads sets `message.role`
        # to either, so it could only ever be dead code pretending to be a
        # supported case.
        if raw_role == "user" and has_tool_result and not text.strip():
            role = "tool"
        else:
            role = raw_role
            if role == "user":
                user_turns += 1

        if not model and isinstance(msg, dict) and msg.get("model"):
            model = str(msg["model"])

        if role:
            messages.append(Message(role=role, content=text))

        for block in content_blocks:
            if isinstance(block, dict) and block.get("type") == "tool_use":
                tool_names.append(str(block.get("name") or "unknown"))
                if block.get("id"):
                    tool_names_by_id[str(block["id"])] = tool_names[-1]
                    tool_inputs_by_id[str(block["id"])] = tool_text(block.get("input"))
            if isinstance(block, dict) and block.get("type") == "tool_result":
                tool_use_id = str(block.get("tool_use_id") or "")
                tool_results.append(_tool_result(block, tool_use_id, tool_names_by_id, tool_inputs_by_id))
            if isinstance(block, dict) and block.get("type") == "tool_result" and block.get("is_error"):
                tool_errors += 1
                errors_by_name[tool_names_by_id.get(str(block.get("tool_use_id") or ""), "unknown")] += 1

    message_tuple = tuple(messages)
    transcript = render_transcript(message_tuple)

    return ConversationRecord(
        source="analyst",
        thread_id=thread_id,
        conversation_start=min(timestamps) if timestamps else None,
        conversation_end=max(timestamps) if timestamps else None,
        transcript=transcript,
        messages=message_tuple,
        turn_count=user_turns,
        message_count=len(messages),
        tool_call_count=len(tool_names),
        tool_names=tuple(tool_names),
        tool_error_count=tool_errors,
        tool_error_count_by_name=dict(errors_by_name),
        tool_results=tuple(tool_results),
        # The JSONL carries no run-status field; absence of evidence is not
        # an error, so this stays clean and the LLM verdict decides.
        last_run_status=None,
        error_types=(),
        # No thumbs on this corpus. None, never 0 — 0 would read as neutral
        # feedback that was never given.
        explicit_feedback_rating=None,
        total_tokens=None,
        total_cost=None,
        primary_model=model,
        # No agent run behind a laptop session, so nothing can report what
        # became of its work.
        external_outcome_rating=None,
        user_id=user_id,
    )


class FacetsProcessor:
    """Extract facets for one analyst session per call."""

    name = "facets"
    #: Hourly. Facet extraction is not time-critical and each tick can cost
    #: real money, so it runs far less often than the cheap local processors.
    #: Declared for the contract's sake; the cadence that actually fires is
    #: the scheduler's ``SCHEDULER_SESSION_FACETS_INTERVAL`` row, whose
    #: default (3600s) mirrors this value.
    cadence_minutes = 60
    version = PROMPT_VERSION
    accepts_newer_versions = True

    def __init__(
        self,
        extractor: StructuredExtractor,
        *,
        model: str,
        repo_factory: Callable[[], Any],
        max_sessions_per_run: int | None = None,
        knowledge_signals: bool = False,
        memory_extractor: StructuredExtractor | None = None,
        sensitivity: SensitivityConfig | None = None,
    ) -> None:
        self._extractor = extractor
        self._memory_extractor = memory_extractor or extractor
        self._model = model
        self._repo_factory = repo_factory
        self._knowledge_signals = knowledge_signals
        self._sensitivity = sensitivity
        self.version = facets_prompt_version(knowledge_signals=knowledge_signals, sensitivity=sensitivity is not None)
        #: Read by ``/api/admin/run-session-processor`` (via ``getattr``, so
        #: no other processor has to declare it) and passed to the runner as
        #: its attempt cap for this tick. This is how
        #: ``session_analysis.max_conversations_per_run`` — documented as
        #: "per scheduler tick, per corpus" — reaches the ANALYST corpus;
        #: without it the analyst side was bounded only by the generic
        #: ``SESSION_PROCESSOR_MAX_PER_RUN`` env default and an operator
        #: lowering the YAML knob to cap a backfill was silently ignored.
        #: The endpoint takes the TIGHTER of the two, so the platform-wide
        #: protective ceiling still applies.
        self.max_sessions_per_run = max_sessions_per_run

    @property
    def knowledge_signals(self) -> bool:
        return self._knowledge_signals

    @property
    def model(self) -> str:
        return extractor_model(self._extractor) or self._model

    def process_session(
        self,
        session_path: Path,
        username: str,
        session_key: str,
        conn: duckdb.DuckDBPyConnection,
        **kwargs: object,
    ) -> ProcessorResult:
        # ``**kwargs`` is load-bearing, not defensive padding: the runner calls
        # every processor with ``user_id=resolved_uid`` (see
        # ``services/session_pipeline/runner.py``), and a processor that does
        # not consume that context still has to ACCEPT it. Without this, every
        # analyst session raises TypeError before extraction, the runner leaves
        # the state row unwritten, and each tick retries the same files forever
        # while producing no facets. ``verification.py`` carries the same
        # parameter for the same reason.
        turns = parse_jsonl(session_path)
        if not turns:
            return ProcessorResult(items_count=0, free=True)

        thread_id = thread_id_of(turns) or session_key
        arrived_at = datetime.fromtimestamp(session_path.stat().st_mtime, UTC)

        # Chat sessions are NOT this driver's corpus, even though they share a
        # directory. `run_processor` exports recently-active chat sessions as
        # `<user_id>/chat-<chat_id>.jsonl` before every scan
        # (`_sweep_chat_session_exports`); without a guard the same
        # conversation is extracted twice — here as source="analyst" and by
        # `app/worker/kinds_session_facets.py` as source="chat". The key is
        # (source, thread_id), so the rows do not collide: both persist,
        # double-billing the LLM and double-counting the conversation in every
        # aggregate.
        #
        # The test is the export's own SIGNATURE, not its filename. The
        # exporter names the file after the chat id AND writes that same id as
        # every turn's `sessionId` (`app/chat/session_export.py::
        # messages_to_turns`), so `chat-<sessionId>.jsonl` identifies a file
        # this instance generated. Keying on the `chat-` prefix alone would be
        # a naming convention masquerading as provenance, and the upload API
        # accepts any safe filename — an analyst who uploaded
        # `chat-quarterly-review.jsonl` would silently never get facets.
        #
        # The chat driver keeps this corpus because it sees strictly more:
        # feedback verdicts (Rule 1), real token costs, and recorded error
        # status from the llm_calls ledger, none of which survives the export.
        if session_key.rsplit("/", 1)[-1] == f"{_CHAT_SESSION_PREFIX}{thread_id}.jsonl":
            return ProcessorResult(items_count=0, free=True)

        if store_owns_file(session_key, session_path.name, turns):
            return ProcessorResult(items_count=0, free=True)

        raw_user_id = kwargs.get("user_id")
        user_id = str(raw_user_id) if raw_user_id else None
        if held_by_another_owner(thread_id, user_id):
            thread_id = session_key
        record = record_from_turns(turns, thread_id=thread_id, user_id=user_id)
        return self.analyse(record, arrived_at=arrived_at)

    def analyse(
        self,
        record: ConversationRecord,
        *,
        force: bool = False,
        arrived_at: datetime | None = None,
        capture_memory: bool = True,
    ) -> ProcessorResult:
        thread_id = record.thread_id
        if not record.has_conversation:
            logger.debug("facets: %s holds no conversation, skipping", thread_id)
            return ProcessorResult(items_count=0, free=True)
        if marked_private(record.user_id, [thread_id]):
            logger.info("facets: analyst/%s is private, skipping", thread_id)
            return ProcessorResult(items_count=0, free=True)

        repo = self._repo_factory()
        # (conversation_end, prompt_version) — the version half is what makes a
        # deliberate prompt change actually reprocess. Without it a `version`
        # bump re-offers every file and then skips every one of them.
        cached = repo.get_cache_key("analyst", thread_id)
        if not force and already_extracted(cached, record.conversation_end, self.version) and not self._unclassified(thread_id):
            refs = (
                _pending_refs(thread_id, record.conversation_end)
                if self._knowledge_signals and capture_memory and not self._held_back(thread_id)
                else None
            )
            if refs is not None:
                _settle_capture(
                    thread_id,
                    _guarded_capture(
                        thread_id,
                        lambda: retry_capture(
                            record,
                            refs,
                            self._memory_extractor,
                            model=extractor_model(self._memory_extractor) or self._model,
                            arrived_at=arrived_at,
                            deadline=_capture_deadline(),
                        ),
                    ),
                )
            logger.debug("facets: %s unchanged, skipping", thread_id)
            return ProcessorResult(items_count=0, free=refs is None)

        # A raise here is deliberate: the runner will NOT mark the session
        # processed, so a transient LLM failure retries on the next tick.
        try:
            facets = extract_facets(
                record,
                self._extractor,
                model=self._model,
                timeout_s=_call_budget(),
                knowledge_signals=self._knowledge_signals,
                sensitivity=self._sensitivity,
            )
        except FacetExtractionError as exc:
            refusal = provider_refusal(exc, self._model)
            if refusal is None:
                raise
            raise refusal from refusal.cause
        if not capture_memory:
            facets = replace(facets, knowledge_signals=())
        with analyst_mark_held(record) as private:
            stored = not private and repo.upsert(facets.to_row())
            decision = NORMAL
            if not private and stored and self._sensitivity is not None:
                decision = self._store_classification(facets)
        if private:
            logger.info("facets: analyst/%s was marked private during extraction, storing nothing", thread_id)
            return ProcessorResult(items_count=0)
        if not stored:
            # See SessionFacetsRepositoryPg.upsert: a concurrent pass already
            # stored a newer extraction of this conversation. The stored row
            # wins; this session still counts as processed.
            logger.info(
                "session-facets: kept a newer stored row for analyst/%s, discarding this one",
                record.thread_id,
            )
        elif capture_memory and decision == NORMAL:
            _settle_capture(
                record.thread_id,
                _guarded_capture(
                    record.thread_id,
                    lambda: capture_memory_signals(
                        facets,
                        self._memory_extractor,
                        model=extractor_model(self._memory_extractor) or self._model,
                        arrived_at=arrived_at,
                        deadline=_capture_deadline(),
                    ),
                ),
            )
        return ProcessorResult(items_count=1)

    def _store_classification(self, facets: Facets) -> str:
        return store_classification(facets, self._sensitivity)

    def _unclassified(self, thread_id: str) -> bool:
        if self._sensitivity is None:
            return False
        return thread_id not in session_classification_repo().rows_for_threads("analyst", [thread_id])

    def _held_back(self, thread_id: str) -> bool:
        if self._sensitivity is None:
            return False
        return thread_id in session_classification_repo().held_back("analyst", [thread_id], fail_safe=True)


def store_classification(facets: Facets, config: SensitivityConfig) -> str:
    scored = facets.sensitivity
    scores = dict(scored.scores) if scored is not None else {}
    decision = NORMAL if facets.is_probe else decide(scores, config)
    session_classification_repo().upsert(
        source="analyst",
        thread_id=facets.record.thread_id,
        user_id=facets.record.user_id,
        scores=scores,
        reasons=dict(scored.reasons) if scored is not None else {},
        decision=decision,
        thresholds_version=config.version,
        model=facets.model,
        prompt_version=facets.prompt_version,
        conversation_end=facets.record.conversation_end,
    )
    if decision != NORMAL:
        from src.session_purge import withdraw_held_signals

        withdraw_held_signals([facets.record.thread_id])
    return decision


def facets_config_fingerprint() -> "tuple | None":
    """What :func:`build_facets_processor` bakes into the processor it builds,
    or ``None`` when it would refuse to build one (feature off, or the analyst
    corpus not enabled).

    The registry caches the processor, which keeps the model and the per-run cap
    it was built with; it compares this fingerprint to the one it was built for
    and rebuilds on a difference, so a config save reaches scheduled runs
    without an API restart.
    """
    from app.instance_config import get_session_analysis_config

    cfg = get_session_analysis_config()
    if cfg is None or "analyst" not in cfg["corpora"]:
        return None
    try:
        from app.instance_config import load_instance_config

        ai_config = (load_instance_config() or {}).get("ai")
    except Exception:  # noqa: BLE001 - mirrors build_facets_processor's own fallback
        ai_config = None
    from app.instance_config import get_memory_config, get_session_sensitivity_config
    from connectors.llm.routing import routing_enabled

    return (
        routing_enabled(),
        cfg["model"],
        cfg["max_conversations_per_run"],
        repr(sorted(ai_config.items())) if isinstance(ai_config, dict) else repr(ai_config),
        get_memory_config() is not None,
        configured_memory_model(),
        get_session_sensitivity_config(),
    )


def build_facets_processor() -> FacetsProcessor:
    """Construct from instance config + env. Raises when the feature is off
    or the LLM is unconfigured — the registry catches that and simply omits
    the processor, exactly as it does for verification."""
    from app.instance_config import get_memory_config, get_session_analysis_config, get_session_sensitivity_config
    from app.worker.kinds_session_facets import session_analysis_extractor
    from src.repositories import session_facets_repo

    cfg = get_session_analysis_config()
    if cfg is None:
        raise RuntimeError("session_analysis is disabled")
    if "analyst" not in cfg["corpora"]:
        raise RuntimeError("session_analysis: analyst corpus not enabled")

    extractor = session_analysis_extractor(cfg["model"], "session_facets")
    # Read the model back OFF THE EXTRACTOR, never off cfg. When there is no
    # `ai:` block, `create_extractor_from_env_or_config` falls back to an
    # env-credential extractor pinned to its own DEFAULT_MODEL and silently
    # ignores `session_analysis.model` — trusting cfg here would stamp every
    # `session_facets` row (and the llm_calls provenance beside it) with a
    # model that never ran, which is worse than the pin not applying.
    model = extractor_model(extractor) or cfg["model"] or "unknown"
    knowledge_signals = get_memory_config() is not None
    if cfg["model"] and model != cfg["model"]:
        logger.warning(
            "session_analysis.model=%r could not be applied: no `ai:` block in "
            "instance.yaml, so the LLM was built from environment credentials "
            "on %r. Add an `ai:` block to pin the model.",
            cfg["model"],
            model,
        )
    return FacetsProcessor(
        extractor=extractor,
        model=model,
        repo_factory=session_facets_repo,
        max_sessions_per_run=cfg["max_conversations_per_run"],
        knowledge_signals=knowledge_signals,
        memory_extractor=build_memory_extractor() if knowledge_signals else None,
        sensitivity=get_session_sensitivity_config(),
    )
