"""Chat-corpus driver — facet extraction over ``chat_sessions``.

A worker job rather than a ``SessionProcessor``: chat conversations are rows
in Postgres, not files on disk, so the walk is a keyset page over
``conversation_export.iter_conversations`` — the same assembly the push sink
uses, reused rather than reimplemented — resuming from a durable watermark in
the existing ``export_watermarks`` table under its own sink name.

**The watermark is a keyset position, not a record timestamp.** It is the
``(last_message_at, id)`` pair ``iter_conversations`` returns in its own
``keys``, straight off the ``chat_sessions`` row — never the record body's
``conversation_end`` (the last MESSAGE's timestamp, which can diverge from
the session's ``last_message_at`` on a forked session, and is ``None``
altogether for a session with no message rows left). Deriving it from the
body would (a) skip every session in the gap the moment the two diverge,
because ``list_completed_between`` filters on ``last_message_at`` and the
watermark only moves forward, and (b) stall the walk permanently on a page
whose last records carry no ``conversation_end`` at all. The stored
``cursor_id`` is handed back as ``iter_conversations``'s ``cursor`` so the
resume uses the same strict keyset ``>`` clause an in-run page turn uses —
mirroring ``app/worker/kinds_conversation_export.py`` exactly.

Every facet decision lives in ``src/session_analysis``, shared with the
analyst driver. This module owns only the record mapping and the walk.

Conversations in a page are extracted concurrently, bounded by
``session_analysis.max_concurrent``, under a wall-clock budget — one
blocking LLM call each, up to ``max_conversations_per_run`` of them, is more
than a single tick should serialise.

**A second, feedback-ordered cursor catches late thumbs.** The walk above
only ever moves forward through ``(last_message_at, id)``, and a
thumbs-up/down writes to ``chat_message_feedback`` — touching neither that
column nor ``conversation_end``. So a thumb on an already-extracted
conversation satisfies no revisit mechanism at all: the walk has passed it,
and its ``(conversation_end, prompt_version)`` cache key still matches, so
it reads as already done. Its verdict would stay stale forever even though
explicit feedback is reconciliation Rule 1, the highest-precedence signal
there is. :func:`_sweep_feedback_updates` runs after the main walk on every
tick (see :data:`FEEDBACK_WATERMARK_NAME`) and re-decides just those rows —
**reconciled in place, with no LLM call**, because Rules 1-2 (a human
thumb, then an external outcome — both ``chat_message_feedback`` rows) return
before rules 3-6 and need only the rating plus two columns the row already
carries.

The job is registered unconditionally and no-ops when the feature is off,
when the chat corpus is excluded, or on a DuckDB-backed instance — so a
stray or manual enqueue on an instance that never turned this on is harmless.
"""

from __future__ import annotations

import logging
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import fields, replace
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

from app.instance_config import get_memory_config, get_public_link_base, get_session_analysis_config
from src.observability.brain_step import Step, brain_step
from src.corporate_memory.autopilot import improve_at_once
from connectors.llm.exceptions import TRANSIENT_LLM_ERRORS
from src.agent_runs import TASK_YIELD, UNATTENDED_TRIGGER_KINDS, end_reason
from src.corporate_memory.capture import (
    CaptureStatus,
    capture_memory_signals,
    defer_capture,
    due_captures,
    retry_capture,
    unreadable_capture,
)
from src.corporate_memory.brain_links import definitions_for
from src.corporate_memory.llm_client import build_memory_extractor
from src.observability.llm_context import current_llm_context, llm_context
from src.repositories import (
    agent_runs_repo,
    agent_tasks_repo,
    chat_message_feedback_repo,
    export_watermarks_repo,
    session_facets_repo,
)
from src.repository_errors import RequiresPostgresBackend
from src.session_analysis.extract import (
    MIN_CALL_BUDGET_S,
    FacetExtractionError,
    FacetsProviderRefused,
    extract_facets,
    provider_refusal,
)
from src.session_analysis.llm_model import extractor_model
from src.session_analysis.prompt import render_transcript
from src.session_analysis.reconcile import reconcile_recorded_feedback
from src.session_analysis.record import (
    PROMPT_VERSION,
    ConversationRecord,
    Message,
    ToolResult,
    already_extracted,
    facets_prompt_version,
    tool_text,
)

logger = logging.getLogger(__name__)

#: Sink name in ``export_watermarks``. Distinct from the push sink's own
#: names so the two walk independently.
#:
#: The PROMPT_VERSION suffix is load-bearing. The cache key includes the
#: prompt version, so a bump marks every stored row stale — but this driver
#: only ever LOOKS at conversations past its watermark, so a stale row
#: behind that position is never re-fetched and never re-extracted. The
#: analyst corpus does not have this problem: its framework re-offers every
#: file when the processor's ``version`` rises.
#:
#: Versioning the sink name fixes it without a migration or a reset flag: a
#: bump names a watermark that does not exist yet, so the walk restarts from
#: the beginning of the corpus and the per-row version check then skips
#: whatever the new generation has already covered. The previous
#: generation's row is simply left behind, which is a few bytes and an
#: audit trail of when each generation started.
WATERMARK_NAME = f"session_facets:v{PROMPT_VERSION}"


def walk_watermark_name(version: int) -> str:
    return f"session_facets:v{version}"


ENDING_KEPT_WATERMARK = "session_facets:ending_kept"
DELIVERED_RESULT_WATERMARK = "session_facets:delivered_result"
CORRECT_REFUSAL_SINCE_WATERMARK = "session_facets:correct_refusal_since"
PROMPT_AUTHOR_WATERMARK = "session_facets:prompt_author"


def note_ending_kept_rendering() -> None:
    export_watermarks_repo().set_if_absent(ENDING_KEPT_WATERMARK, datetime.now(UTC), "")


def note_delivered_result_rendering() -> None:
    export_watermarks_repo().set_if_absent(DELIVERED_RESULT_WATERMARK, datetime.now(UTC), "")


def note_prompt_author_rendering() -> None:
    export_watermarks_repo().set_if_absent(PROMPT_AUTHOR_WATERMARK, datetime.now(UTC), "")


def note_correct_refusal_cutover() -> None:
    export_watermarks_repo().set_if_absent(CORRECT_REFUSAL_SINCE_WATERMARK, datetime.now(UTC), "")


#: The late-feedback sweep's own watermark (issue #2542). A thumbs-up/down is
#: reconciliation Rule 1 — the highest-precedence signal there is — but it
#: lands in ``chat_message_feedback``, which moves neither
#: ``chat_sessions.last_message_at`` nor ``conversation_end``. So a thumb on
#: an already-extracted conversation satisfies NEITHER revisit mechanism: the
#: keyset walk above has passed it, and the ``(conversation_end,
#: prompt_version)`` cache key is unchanged so it reads as already done. The
#: verdict would stay stale permanently and the dashboard would keep
#: reporting a success the user explicitly said was not one.
#:
#: This is the same second cursor ``app/worker/kinds_conversation_export.py``
#: keeps for the same reason, ordered by feedback time instead of by
#: conversation time. Suffixed onto the main name so the two move
#: independently; carries the same PROMPT_VERSION for the same reason the
#: main one does (see :data:`WATERMARK_NAME`).
FEEDBACK_WATERMARK_NAME = f"{WATERMARK_NAME}:feedback"

#: Cap on conversations re-reconciled per tick. Mirrors the export sink's own
#: ``FEEDBACK_SWEEP_LIMIT`` and is independent of
#: ``max_conversations_per_run``, which bounds LLM CALLS — this sweep makes
#: none, so it is bounded only to keep one tick's database work predictable.
FEEDBACK_SWEEP_LIMIT = 500

#: How far the feedback window's upper bound lags real time.
#:
#: ``chat_message_feedback.updated_at`` is stamped from PostgreSQL's
#: ``current_timestamp``, which is fixed at TRANSACTION START — so a feedback
#: write can carry an ``updated_at`` earlier than a freshly-read ``now()`` and
#: still be invisible to this sweep's own SELECT snapshot. Sweeping up to
#: ``now()`` and parking the cursor there would leave that row in NO window:
#: too late for the sweep that ran, too old for the one that follows. Since
#: feedback moves neither freshness field, nothing else would ever revisit it.
#:
#: Lagging the bound closes the gap for any transaction shorter than the lag,
#: which a single-row feedback upsert always is by orders of magnitude. The
#: cost is that a thumb is picked up one tick later than it might have been —
#: against a sweep whose whole purpose is catching feedback that arrives
#: minutes or days late, that is not a cost worth optimising.
FEEDBACK_VISIBILITY_LAG = timedelta(seconds=60)

#: How long the sweep waits for a conversation's FIRST facet row before
#: giving up on applying a thumb to it.
#:
#: A first extraction can already be in flight when feedback lands: the job
#: read the conversation with no feedback, and its insert — the row's first
#: version — has nothing stored to be ordered against, so it lands stale. If
#: the sweep had already stepped past that thumb (there was no row to
#: reconcile, so it looked done), nothing would ever revisit it.
#:
#: Waiting closes that race; waiting FOREVER would recreate a worse one. A
#: conversation whose extraction fails permanently would pin the cursor and
#: block every later thumb in the corpus — the same "one poisoned
#: conversation stops everything behind it" failure the main walk explicitly
#: refuses (see `_TRANSIENT_LLM_ERRORS`). So the wait is bounded: past this
#: window the sweep gives up on that one conversation and moves on, and the
#: thumb is applied by the next extraction of it instead.
PENDING_EXTRACTION_GRACE = timedelta(minutes=30)

#: Failure classes worth holding the watermark for. A rate limit or a
#: timeout is the provider saying "not now", so the conversation deserves
#: another tick. Everything else — a refusal, an unparseable response, an
#: unsupported request, a bad key — fails identically on every retry, and
#: holding for those turns one poisoned conversation into a total stall:
#: the page it sits on is re-read forever and nothing past it is ever
#: fetched. Advancing past a permanent failure loses that ONE conversation
#: until it next changes; holding loses every conversation after it.
_TRANSIENT_LLM_ERRORS = TRANSIENT_LLM_ERRORS


def _is_transient(exc: BaseException) -> bool:
    """Is this worth retrying on the next tick?

    ``extract_facets`` wraps the provider error as ``FacetExtractionError``
    with ``raise ... from exc``, so the typed cause is on ``__cause__``.
    """
    return isinstance(getattr(exc, "__cause__", None), _TRANSIENT_LLM_ERRORS)


TICK_BUDGET_SECONDS = 240

MIN_CALL_TIMEOUT_SECONDS = 5.0

#: A watermark-less first run walks every conversation ever held — mirrors
#: ``app/worker/kinds_conversation_export.py``'s own ``_EPOCH``.
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def _parse_ts(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if isinstance(value, str) and value:
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    return None


def _feedback_seen_at(feedback: Any) -> datetime | None:
    """Newest ``updated_at`` across a conversation's feedback rows.

    The version stamp for whatever verdict is computed from this snapshot.
    Two writers (a full extraction and the late-feedback sweep) both decide
    Rule 1 from a feedback snapshot, and nothing else on the row can ORDER
    two such verdicts — both say ``explicit_feedback``, at the same
    conversation state and prompt generation. This is what makes "newer
    feedback wins" decidable instead of "whoever committed last".

    ``updated_at``, not ``created_at``: a verdict FLIP rewrites the former
    and leaves the latter alone, and a flip is exactly the case that needs
    ordering. ``None`` when nothing carries a usable timestamp, which orders
    below every real one.
    """
    if not isinstance(feedback, list) or not feedback:
        return None
    stamps = []
    for f in feedback:
        if not isinstance(f, dict):
            continue
        stamp = _parse_ts(f.get("updated_at")) or _parse_ts(f.get("created_at"))
        if stamp is not None:
            stamps.append(stamp)
    return max(stamps) if stamps else None


#: ``chat_message_feedback.source`` of a row written by the agent-runs
#: outcome endpoint rather than by a person (migration 0152).
EXTERNAL_OUTCOME_SOURCE = "external_outcome"


def _is_external_outcome(entry: dict) -> bool:
    """A row with no ``source`` is a human thumb: every row written before
    migration 0152 is one, and the column defaults to ``'user'``."""
    return entry.get("source") == EXTERNAL_OUTCOME_SOURCE


def _outcome_run_key(f: dict) -> str:
    """The run an external-outcome row belongs to. Rows are keyed
    ``user_id="external:<run_id>:<kind>"`` (``app/api/agent_runtime.py::
    record_agent_run_outcome``); an older ``external:<kind>`` row has no run
    and groups under ``""``."""
    user_id = str(f.get("user_id") or "")
    parts = user_id.split(":")
    return parts[1] if len(parts) >= 3 and parts[0] == "external" else ""


def _external_outcome_rating(feedback: Any) -> int | None:
    """The conversation's external-outcome rating, or None when there is none.

    Two rules, because a conversation can hold several agent runs:

    - **within one run, latest wins** — its outcomes are a timeline of one
      piece of work (merged then reverted did not land; reopened and merged
      again did), so an older failure must not outvote the outcome that
      superseded it. Ordered by ``updated_at`` (a re-report of the same kind
      rewrites that, not ``created_at``); an entry with no usable timestamp
      orders below every stamped one, and a tie keeps list order;
    - **across runs, pessimistic** — independent runs are independent pieces
      of work, and when report time says nothing about which superseded which,
      one run whose work failed means the conversation did not fully land.
      The same safe read :func:`_feedback_rating` takes for human thumbs.
    """
    if not isinstance(feedback, list) or not feedback:
        return None
    latest: dict[str, tuple[datetime, int, int]] = {}
    floor = datetime.min.replace(tzinfo=UTC)
    for position, f in enumerate(feedback):
        if not isinstance(f, dict) or not _is_external_outcome(f):
            continue
        verdict = f.get("verdict")
        if verdict == "up":
            rating = 1
        elif verdict == "down":
            rating = -1
        else:
            continue
        stamp = _parse_ts(f.get("updated_at")) or _parse_ts(f.get("created_at")) or floor
        if stamp.tzinfo is None:
            # A naive stamp cannot be compared with an aware one; the
            # database writes UTC, so read it as UTC rather than raise.
            stamp = stamp.replace(tzinfo=UTC)
        candidate = (stamp, position, rating)
        key = _outcome_run_key(f)
        best = latest.get(key)
        if best is None or candidate[:2] >= best[:2]:
            latest[key] = candidate
    if not latest:
        return None
    return min(entry[2] for entry in latest.values())


def _feedback_rating(feedback: Any) -> int | None:
    """Single HUMAN rating for the conversation, pessimistic when mixed.

    External-outcome rows (``source='external_outcome'``) are skipped here —
    they are a different signal with their own rung, read by
    :func:`_external_outcome_rating`.

    Any thumbs-down means the conversation did not fully land, even if
    something else in it did — the safe read for a quality signal.

    Reads ``verdict`` — ``"up"`` / ``"down"`` — per
    ``src/conversation_export.py::_feedback_entry`` (the exported
    ``feedback_json`` entry shape is ``{"turn_id", "user_id", "verdict",
    "comment", "created_at"}``) and the submission body's
    ``verdict: Literal["up", "down"]`` at ``app/api/chat.py``. There is no
    ``"rating"`` field anywhere in this codebase's feedback vocabulary. An
    unrecognised or absent verdict contributes nothing rather than ``0`` —
    ``0`` would read as an explicit neutral rating and could incorrectly
    satisfy Rule 1's ``explicit_feedback_rating is not None`` gate for a
    conversation nobody actually rated.
    """
    if not isinstance(feedback, list) or not feedback:
        return None
    ratings = []
    for f in feedback:
        if not isinstance(f, dict) or _is_external_outcome(f):
            continue
        verdict = f.get("verdict")
        if verdict == "up":
            ratings.append(1)
        elif verdict == "down":
            ratings.append(-1)
    if not ratings:
        return None
    return -1 if any(r < 0 for r in ratings) else 1


def record_from_conversation(conv: dict) -> ConversationRecord:
    """Map a conversation-export record onto the shared input contract."""
    raw_messages = conv.get("messages_json") or []
    messages = tuple(
        Message(
            role=str(m.get("role") or ""),
            content=str(m.get("content") or ""),
            by_other_person=bool(m.get("by_other_person")),
            by_agent=bool(m.get("by_agent")),
            author_user_id=m.get("author_user_id") or None,
            turn_id=str(m.get("turn_id") or ""),
        )
        for m in raw_messages
        if isinstance(m, dict)
    )
    transcript = render_transcript(messages)

    # ``tool_name``, not ``name`` — the exported ``tool_calls_json`` entry
    # shape (``src/conversation_export.py::_tool_calls_from_parts``) is
    # ``{"turn_id", "tool_name", "input", "output", "is_error",
    # "started_at"}``. ``is_error`` genuinely is the real key on both sides.
    tool_calls = conv.get("tool_calls_json") or []
    tool_names = tuple(str(t.get("tool_name") or "unknown") for t in tool_calls if isinstance(t, dict))
    last_turn = raw_messages[-1].get("turn_id") if raw_messages and isinstance(raw_messages[-1], dict) else None
    last_turn_tool_names = tuple(
        str(t.get("tool_name") or "unknown")
        for t in tool_calls
        if isinstance(t, dict) and last_turn and t.get("turn_id") == last_turn
    )
    tool_errors = sum(1 for t in tool_calls if isinstance(t, dict) and t.get("is_error"))
    errors_by_name = Counter(
        str(t.get("tool_name") or "unknown") for t in tool_calls if isinstance(t, dict) and t.get("is_error")
    )

    prompt_tokens = conv.get("total_prompt_tokens") or 0
    completion_tokens = conv.get("total_completion_tokens") or 0
    total_tokens = (prompt_tokens + completion_tokens) or None

    last_run_status = conv.get("last_run_status")
    error_types = tuple(str(e) for e in (conv.get("error_types") or []) if e)
    # `statuses_for_sessions` returns the NEWEST status but the DISTINCT
    # error types across every call in the session, so a conversation that
    # errored mid-way and then recovered arrives with last_run_status="ok"
    # and a populated error_types. Passing those through would make
    # `ConversationRecord.has_error` true and hand the conversation to
    # reconciliation Rule 3 as a technical failure — marking a recovered
    # conversation failed and understating the success rate. The last call's
    # status is the conversation's outcome; the earlier types are history.
    if last_run_status == "ok" and error_types:
        error_types = ()
    if conv.get("has_error") and not error_types and last_run_status == "incomplete":
        # ``has_error`` (``build_conversation_record``'s own field, folded
        # from ``llm_calls.status <> 'ok'`` — see
        # ``src/repositories/llm_calls_pg.py::statuses_for_sessions``) is a
        # whole-session ``bool_or``: it is True the moment ANY call in the
        # session was non-``'ok'``, even one that the session later
        # recovered from. ``last_run_status`` is only the MOST RECENT call's
        # status. So this must key on ``last_run_status`` itself, not merely
        # "not error" — a session that errored mid-way and then recovered
        # has ``has_error=True`` but ``last_run_status="ok"``, and must NOT
        # be forced into a technical failure here (that is exactly what
        # ``reconcile.py``'s Rule 3 would do to it).
        #
        # The one case this guard exists for is a genuinely incomplete
        # session: ``last_run_status="incomplete"`` with a ``NULL``
        # ``error_type`` on the ledger row (only rows that reach
        # ``status='error'`` reliably carry one). ``ConversationRecord.
        # has_error`` is a computed property (``bool(error_types) or
        # last_run_status == "error"``) with no lever but these two fields —
        # Task 1's dataclass is frozen and shared with the analyst driver,
        # so no new field can be added — so this surfaces the incomplete
        # run through ``error_types`` instead of silently dropping it.
        # ``"stream_incomplete"`` is not invented here: it is the exact
        # ``error_type`` ``app/api/broker.py`` writes for this same
        # situation (a stream that returned HTTP 200 but never reached a
        # stop reason — status ``"incomplete"``, error_type
        # ``"stream_incomplete"``, confirmed at ``app/api/broker.py``
        # around line 1044-1048), reused rather than a new ad hoc token.
        # This never overwrites the real ``last_run_status`` value (still
        # visible for diagnostics), and never fires when ``error_types``
        # already has something to say (e.g. the interrupted/cancelled
        # markers already fold their own marker in upstream).
        error_types = ("stream_incomplete",)

    return ConversationRecord(
        # Always "chat", never the per-surface value: `source` is the CORPUS
        # discriminator and part of the primary key. The surface (web, slack,
        # api) lives inside the conversation record, not in the key.
        source="chat",
        thread_id=str(conv.get("thread_id") or ""),
        conversation_start=_parse_ts(conv.get("conversation_start")),
        conversation_end=_parse_ts(conv.get("conversation_end")),
        transcript=transcript,
        messages=messages,
        turn_count=int(conv.get("turn_count") or 0),
        message_count=int(conv.get("message_count") or len(messages)),
        tool_call_count=int(conv.get("tool_call_count") or len(tool_names)),
        tool_names=tool_names,
        tool_error_count=tool_errors,
        tool_error_count_by_name=dict(errors_by_name),
        last_run_status=last_run_status,
        error_types=error_types,
        explicit_feedback_rating=_feedback_rating(conv.get("feedback_json")),
        total_tokens=total_tokens,
        total_cost=conv.get("total_cost"),
        primary_model=conv.get("primary_model"),
        external_outcome_rating=_external_outcome_rating(conv.get("feedback_json")),
        user_id=str(conv["user_id"]) if conv.get("user_id") else None,
        agent_id=str(conv["agent_id"]) if conv.get("agent_id") else None,
        last_turn_tool_names=last_turn_tool_names,
        tool_results=tuple(
            ToolResult(
                tool_name=str(t.get("tool_name") or "unknown"),
                output=tool_text(t.get("output")),
                input=tool_text(t.get("input")),
                turn_id=str(t.get("turn_id") or ""),
                is_error=bool(t.get("is_error")),
            )
            for t in tool_calls
            if isinstance(t, dict)
        ),
    )


def with_public_host(records: list[ConversationRecord]) -> list[ConversationRecord]:
    host = urlsplit(get_public_link_base()).hostname
    return [replace(record, public_host=host) for record in records] if host else records


def with_run_ends(records: list[ConversationRecord]) -> list[ConversationRecord]:
    try:
        runs = agent_runs_repo().latest_run_ends([record.thread_id for record in records])
        ends = {thread: end_reason(run) for thread, run in runs.items()}
        delivering = {
            thread: str(run["id"])
            for thread, run in runs.items()
            if ends[thread] == "completed" and run.get(TASK_YIELD) == "deliver"
        }
        delivered = agent_tasks_repo().delivered_results(delivering.values()) if delivering else {}
    except RequiresPostgresBackend:
        return records
    deliveries = {thread: delivered[run_id] for thread, run_id in delivering.items() if run_id in delivered}
    topics = _chat_readiness([topic for topic, _text in deliveries.values()]) if deliveries else {}
    out = []
    for record in records:
        if record.thread_id not in runs:
            out.append(record)
            continue
        topic, text = deliveries.get(record.thread_id, (None, None))
        readiness = topics.get(topic, "wait") if topic else None
        out.append(
            replace(
                record,
                run_end_reason=ends[record.thread_id],
                delivered_result=text if readiness == "ready" else None,
                delivery_readiness=readiness,
            )
        )
    return out


def with_unattended(records: list[ConversationRecord]) -> list[ConversationRecord]:
    try:
        unattended = agent_runs_repo().session_ids_for_trigger_kinds(
            [record.thread_id for record in records], tuple(sorted(UNATTENDED_TRIGGER_KINDS))
        )
    except RequiresPostgresBackend:
        return records
    return [replace(record, unattended=True) if record.thread_id in unattended else record for record in records]


def _personal_capture_on() -> bool:
    from src.corporate_memory.personal_capture import personal_capture_on

    return personal_capture_on()


def _skipped(reason: str) -> dict:
    return {"status": "skipped", "reason": reason, "processed": 0}


def session_analysis_legacy_model(model: str | None, ai: dict | None) -> str | None:
    from connectors.llm.factory import provider_settings

    return model if provider_settings(ai) else None


def facets_legacy_model() -> str | None:
    from app.instance_config import get_value
    from src.corporate_memory.llm_client import ai_block

    model = str(get_value("session_analysis", "model", default="") or "").strip()
    return session_analysis_legacy_model(model or None, ai_block())


def session_analysis_extractor(model: str | None, purpose: str) -> Any:
    from connectors.llm import create_routed_extractor
    from src.corporate_memory.llm_client import ai_block

    ai = ai_block()
    return create_routed_extractor(
        "session_analysis",
        purpose=purpose,
        legacy_model=session_analysis_legacy_model(model, ai),
        ai_config=ai or {},
    )


def _chat_readiness(thread_ids: list[str]) -> dict[str, str]:
    from app.auth.session_sensitivity import chat_analysis_readiness

    return chat_analysis_readiness(thread_ids)


def run_session_facets(payload: dict) -> dict:
    """One tick: walk unprocessed chat conversations, extract, upsert, advance.

    Returns a summary dict; never raises for an expected off-state, because
    a disabled feature is not a job failure.
    """
    cfg = get_session_analysis_config()
    if cfg is None:
        return _skipped("session_analysis disabled")
    if "chat" not in cfg["corpora"]:
        return {
            **_skipped("chat corpus not enabled"),
            "correct_refusals_checked": _sweep_correct_refusals(time.monotonic() + TICK_BUDGET_SECONDS),
        }
    knowledge_signals = get_memory_config() is not None
    personal_signals = knowledge_signals and _personal_capture_on()
    version = facets_prompt_version(knowledge_signals=knowledge_signals, personal_signals=personal_signals)
    walk_name = walk_watermark_name(version)

    try:
        facets_repo = session_facets_repo()
        watermarks = export_watermarks_repo()
    except RequiresPostgresBackend:
        # DuckDB app-state instance: this feature does not exist there.
        return _skipped("requires the Postgres app-state backend")
    note_correct_refusal_cutover()
    note_delivered_result_rendering()
    if personal_signals:
        note_ending_kept_rendering()

    # Tolerated, not fatal. Reconciling late feedback reads and writes
    # Postgres and makes no model call at all, so an instance that has facet
    # rows and has since lost its provider credentials must still apply a new
    # thumb. Building the extractor up front meant the whole tick aborted
    # here and the stale verdict stood forever. The main walk is what
    # genuinely needs the model, so only it is skipped — and the outage is
    # reported on the result rather than swallowed.
    extractor_error: BaseException | None = None
    try:
        extractor = session_analysis_extractor(cfg["model"], "session_facets")
        memory_extractor = build_memory_extractor() if knowledge_signals else extractor
    except Exception as exc:
        extractor = None
        memory_extractor = None
        extractor_error = exc
        logger.warning(
            "session-facets: no usable LLM (%s); running the late-feedback sweep before failing",
            exc,
        )
    # Read the model back OFF THE EXTRACTOR, never off cfg. When there is no
    # `ai:` block, `create_extractor_from_env_or_config` falls back to an
    # env-credential extractor pinned to its own DEFAULT_MODEL and silently
    # ignores `session_analysis.model` — trusting cfg here would stamp every
    # `session_facets` row (and the llm_calls provenance beside it) with a
    # model that never ran, which is worse than the pin not applying.
    model = (extractor_model(extractor) if extractor is not None else None) or cfg["model"] or "unknown"
    if extractor is not None and cfg["model"] and model != cfg["model"]:
        logger.warning(
            "session_analysis.model=%r could not be applied: no `ai:` block in "
            "instance.yaml, so the LLM was built from environment credentials "
            "on %r. Add an `ai:` block to pin the model.",
            cfg["model"],
            model,
        )

    from src.conversation_export import encode_cursor

    watermark = watermarks.get(walk_name)
    if watermark is None:
        since = _EPOCH
        start_cursor = None
    else:
        watermark_ts, watermark_cursor_id = watermark
        since = watermark_ts
        start_cursor = encode_cursor(watermark_ts, watermark_cursor_id)

    # Materialise the page BEFORE processing. The watermark must reflect
    # where the page ended, which is a property of the ordered page, not of
    # whichever worker happened to finish last.
    if extractor is None:
        # Do the feedback work first — it needs no model, and its writes
        # commit independently — then RE-RAISE. The worker marks any returned
        # result completed, so reporting the outage in the result dict would
        # make a dead provider look like a healthy job and job-failure
        # monitoring would never see it. Raising also holds the walk's
        # watermark, which is correct: these conversations are unattempted,
        # not done.
        refreshed = _sweep_feedback_updates(
            facets_repo=facets_repo,
            feedback_repo=chat_message_feedback_repo(),
            watermarks=watermarks,
        )
        logger.info(
            "session-facets: refreshed %d conversation(s) from feedback before failing on the LLM",
            refreshed,
        )
        raise extractor_error

    deadline = time.monotonic() + TICK_BUDGET_SECONDS
    recaptured = (
        _sweep_pending_captures(
            memory_extractor,
            model=extractor_model(memory_extractor) or model,
            deadline=deadline,
            max_concurrent=cfg["max_concurrent"],
            labels={f.name: getattr(current_llm_context(), f.name) for f in fields(current_llm_context())},
        )
        if knowledge_signals
        else 0
    )

    raw_page = _iter_chat_conversations(
        since=since,
        cursor=start_cursor,
        limit=cfg["max_conversations_per_run"],
    )
    if not raw_page:
        # NOT an early return. An empty page is the steady state on an
        # instance that has caught up with its corpus — and that is precisely
        # when a late thumb has no other way of being noticed. Returning here
        # would make the sweep dead code exactly where it matters most.
        return {
            "status": "ok",
            "processed": 0,
            "failed": 0,
            "skipped_cached": 0,
            "signals_recaptured": recaptured,
            "feedback_refreshed": _sweep_feedback_updates(
                facets_repo=facets_repo,
                feedback_repo=chat_message_feedback_repo(),
                watermarks=watermarks,
            ),
            "correct_refusals_checked": _sweep_correct_refusals(deadline),
        }

    # The keyset position of the LAST row on the page — taken from the raw
    # page, before the thread-id filter below, so a trailing row this driver
    # cannot map is stepped over rather than re-fetched on every tick.
    last_key = raw_page[-1][1]

    page = [record_from_conversation(conv) for conv, _key in raw_page]
    page = with_public_host(with_run_ends(with_unattended([r for r in page if r.thread_id and r.has_conversation])))

    # Taken from the SAME export record the verdict is computed from, never
    # re-queried afterwards — a later read could return feedback this record
    # never saw, and the row would then claim a freshness it does not have.
    feedback_seen = {
        str(conv.get("thread_id") or ""): _feedback_seen_at(conv.get("feedback_json")) for conv, _key in raw_page
    }

    # Cached rows are keyed (conversation_end, prompt_version): a prompt
    # change must reprocess the backlog, not be skipped by a matching end —
    # but a row at a NEWER generation is ahead of this worker, not stale, so
    # `already_extracted` compares the version with >= rather than ==. See
    # its docstring: exact-tuple equality made an old worker re-extract (and
    # pay for) conversations a newer one had already done, every tick.
    cached = facets_repo.get_cache_keys("chat", [r.thread_id for r in page])
    candidates = [r for r in page if not already_extracted(cached.get(r.thread_id), r.conversation_end, version)]
    readiness = _chat_readiness([r.thread_id for r in candidates])
    for r in candidates:
        if r.delivery_readiness == "wait" and readiness.get(r.thread_id) == "ready":
            readiness[r.thread_id] = "wait"
    unrated = sum(1 for state in readiness.values() if state == "wait")
    held = sum(1 for state in readiness.values() if state == "never")
    candidates = [r for r in candidates if readiness.get(r.thread_id) == "ready"]
    brain = definitions_for(candidates)

    processed = 0
    failed = 0
    transient_failures = 0
    exhausted = False
    provider_refusals: list[FacetsProviderRefused] = []

    def _one(record):
        remaining = deadline - time.monotonic()
        if remaining < MIN_CALL_BUDGET_S or provider_refusals:
            return None
        try:
            result = extract_facets(
                record,
                extractor,
                model=model,
                timeout_s=remaining,
                knowledge_signals=knowledge_signals,
                personal_signals=personal_signals,
                **({} if brain is None else {"brain_definitions": brain.get(record.thread_id, ())}),
            )
        except FacetExtractionError as exc:
            refusal = provider_refusal(exc, model)
            if refusal is not None:
                provider_refusals.append(refusal)
                return None
            # One bad conversation must not abort the tick. Whether it should
            # also hold the watermark depends on whether it can ever succeed.
            transient = _is_transient(exc)
            logger.warning(
                "session-facets: extraction failed for chat/%s (%s)",
                record.thread_id,
                "transient, will retry" if transient else "permanent, moving on",
            )
            return None if transient else False
        row = result.to_row()
        # Stamp the feedback version THIS record was built from, so a verdict
        # computed from a stale snapshot cannot outrank a fresher one. Set
        # here rather than in `to_row()`: the analyst corpus has no feedback
        # channel, and the shared `Facets` dataclass should not grow a
        # chat-only field.
        row["feedback_seen_at"] = feedback_seen.get(record.thread_id)
        stored = facets_repo.upsert(row)
        if not stored:
            # A concurrent job already stored a NEWER extraction of this same
            # conversation. Not an error and not a retry: the stored row is
            # the current one, so this conversation is handled either way.
            logger.info(
                "session-facets: kept a newer stored row for chat/%s, discarding this one",
                record.thread_id,
            )
        else:
            try:
                captured = capture_memory_signals(
                    result,
                    memory_extractor,
                    model=extractor_model(memory_extractor) or model,
                    arrived_at=record.conversation_end,
                    deadline=deadline,
                )
                improve_at_once(record.source, record.thread_id, captured)
            except Exception:
                logger.exception("memory-signals: capture failed for chat/%s; the sweep retries it", record.thread_id)
        return True

    # Carry the worker's LLM-call labels into the pool threads. The runtime
    # binds `job_id` (and friends) before calling this handler, and
    # `extract_facets` merges its own workload/purpose labels onto whatever
    # context it finds — but a ThreadPoolExecutor thread starts with a FRESH
    # context, so without this every ledger row would carry
    # workload/purpose/subject_id and no originating job, silently breaking
    # "what did job j-123 cost".
    #
    # Re-binding the captured FIELDS rather than replaying a
    # `contextvars.copy_context()` is deliberate: one Context object cannot be
    # entered by several threads at once (`RuntimeError: cannot enter context:
    # ... is already entered`), and the pool runs `max_concurrent` of them.
    parent_labels = {f.name: getattr(current_llm_context(), f.name) for f in fields(current_llm_context())}

    def _one_in_context(record):
        with llm_context(**parent_labels):
            return _one(record)

    with ThreadPoolExecutor(max_workers=cfg["max_concurrent"]) as pool:
        for outcome in pool.map(_one_in_context, candidates):
            if outcome is None:
                # Either the budget ran out before this record started, or it
                # failed transiently. Both mean "come back to this page".
                transient_failures += 1
            elif outcome:
                processed += 1
            else:
                failed += 1
    exhausted = transient_failures > 0

    # Advance unless something on this page can still succeed later.
    #
    #   * budget exhausted, or a TRANSIENT provider failure (rate limit,
    #     timeout) — hold: the walk only moves forward, so advancing would
    #     drop a conversation that would have worked on the next tick.
    #   * a PERMANENT failure (refusal, unparseable response, unsupported
    #     request) — advance anyway. It will fail identically forever, and
    #     holding for it pins this page for good: every later page is never
    #     fetched, so one poisoned conversation silently stops the whole
    #     corpus. Losing that one row is strictly better than losing all of
    #     the ones behind it.
    #
    # Re-reading a held page is cheap: the conversations that succeeded are
    # cached and skipped without an LLM call.
    if not exhausted and not unrated:
        # Monotonic guard. The scheduler's idempotency key only dedupes while
        # a keyed job is queued or running, and the manual enqueue path has no
        # key at all, so two handlers can overlap. Each reads the watermark
        # once at the top, so a slow job finishing last would otherwise write
        # its older cursor over a newer one and make later ticks re-walk pages
        # that were already done. Narrow, not airtight — a conditional UPDATE
        # in the repository would close the remaining window, but that repo is
        # shared with the push sink and is not this change's to redefine.
        # Compare the WHOLE keyset position, never just its timestamp. The
        # walk is ordered `(last_message_at, id)` ascending, so two pages can
        # end at the same timestamp with different ids: a timestamp-only test
        # accepts (10:00, "a") over a stored (10:00, "z") and rewinds the
        # cursor across everything between them. `export_watermarks_repo.get`
        # says the same thing from the other side — "a bare timestamp is not
        # a safe resume point on its own".
        current = watermarks.get(walk_name)
        if current is None or last_key >= tuple(current):
            watermarks.set(walk_name, last_key[0], last_key[1])
        else:
            logger.info(
                "session-facets: watermark already at %s, not rewinding to %s",
                current,
                last_key,
            )

    refreshed = _sweep_feedback_updates(
        facets_repo=facets_repo,
        feedback_repo=chat_message_feedback_repo(),
        watermarks=watermarks,
    )

    if provider_refusals:
        logger.error(
            "session-facets: the provider refused model %r for every conversation (%s); "
            "holding the walk and failing the job",
            model,
            provider_refusals[0].kind,
        )
        raise provider_refusals[0] from provider_refusals[0].cause

    return {
        "status": "ok",
        "processed": processed,
        "failed": failed,
        "skipped_cached": len(page) - len(candidates) - unrated - held,
        "waiting_for_rating": unrated,
        "skipped_held": held,
        "signals_recaptured": recaptured,
        "budget_exhausted": exhausted,
        "feedback_refreshed": refreshed,
        "correct_refusals_checked": _sweep_correct_refusals(deadline),
    }


CAPTURE_SWEEP_LIMIT = 20


def correct_refusal_extractor() -> tuple[Any, str]:
    from app.instance_config import get_value
    from src.session_analysis.correct_refusal import PURPOSE
    from src.session_analysis.llm_model import extractor_model

    model = (
        str(get_value("session_analysis", "correct_refusal", "model", default="") or "").strip()
        or str(get_value("session_analysis", "model", default="") or "").strip()
        or None
    )
    extractor = session_analysis_extractor(model, PURPOSE)
    return extractor, extractor_model(extractor) or model or "unknown"


def check_correct_refusals(
    *, limit: int, dry_run: bool, deadline: float | None = None, extracted_since: datetime | None = None
) -> dict[str, Any]:
    from src.session_analysis.correct_refusal import classify

    facets_repo = session_facets_repo()
    rows = facets_repo.pending_correct_refusal_checks(limit, extracted_since=extracted_since)
    if not rows:
        return {"model": None, "checked": 0, "marked": 0, "results": []}
    extractor, model = correct_refusal_extractor()
    results: list[dict[str, Any]] = []
    marked = 0
    for row in rows:
        if deadline is not None and deadline - time.monotonic() < MIN_CALL_TIMEOUT_SECONDS:
            break
        timeout_s = None if deadline is None else max(MIN_CALL_TIMEOUT_SECONDS, deadline - time.monotonic())
        verdict = classify(extractor, row, timeout_s=timeout_s)
        if verdict is not None and not dry_run:
            stored = facets_repo.mark_correct_refusal(
                row["source"], row["thread_id"], verdict, extracted_at=row["extracted_at"]
            )
            marked += int(stored and verdict)
        results.append({"source": row["source"], "thread_id": row["thread_id"], "correct_refusal": verdict})
    return {"model": model, "checked": len(results), "marked": marked, "results": results}


def _sweep_correct_refusals(deadline: float) -> int:
    cfg = get_session_analysis_config()
    if cfg is None:
        return 0
    try:
        note_correct_refusal_cutover()
        since = export_watermarks_repo().get(CORRECT_REFUSAL_SINCE_WATERMARK)
        outcome = check_correct_refusals(
            limit=cfg["max_conversations_per_run"],
            dry_run=False,
            deadline=deadline,
            extracted_since=since[0] if since else datetime.now(UTC),
        )
    except RequiresPostgresBackend:
        return 0
    return outcome["checked"]


def _sweep_pending_captures(extractor, *, model: str, deadline: float, max_concurrent: int, labels: dict) -> int:
    try:
        due = due_captures("chat", limit=CAPTURE_SWEEP_LIMIT)
    except Exception:
        logger.exception("memory-signals: could not read the pending captures")
        return 0
    if not due:
        return 0
    readiness = _chat_readiness([row["thread_id"] for row in due])
    for row in due:
        if readiness.get(row["thread_id"]) == "never":
            unreadable_capture("chat", row["thread_id"], row["conversation_end"], row["knowledge_signals"])
    due = [row for row in due if readiness.get(row["thread_id"]) == "ready"]
    if not due:
        return 0
    records = chat_capture_records([row["thread_id"] for row in due])

    def _retry(row) -> bool:
        if deadline - time.monotonic() < MIN_CALL_TIMEOUT_SECONDS:
            return False
        thread_id = row["thread_id"]
        record = records.get(thread_id)
        with llm_context(**labels):
            try:
                if record is None or not record.has_conversation:
                    unreadable_capture("chat", thread_id, row["conversation_end"], row["knowledge_signals"])
                    return False
                if record.conversation_end != row["conversation_end"]:
                    defer_capture("chat", thread_id)
                    return False
                status = retry_capture(
                    record,
                    row["knowledge_signals"],
                    extractor,
                    model=model,
                    arrived_at=record.conversation_end,
                    deadline=deadline,
                )
            except Exception:
                logger.exception("memory-signals: capture retry failed for chat/%s", thread_id)
                return False
        return status is CaptureStatus.STORED

    with ThreadPoolExecutor(max_workers=max_concurrent) as pool:
        return sum(pool.map(_retry, due))


def _chat_records(thread_ids: list[str]) -> list[dict]:
    from app.worker.kinds_conversation_export import _repo_bundle
    from src.conversation_export import ConversationExportRepoBundle, records_for_session_ids

    bundle = ConversationExportRepoBundle(content_mode="full", **_repo_bundle())
    return records_for_session_ids(bundle, thread_ids, typed_only=True)


def chat_capture_records(thread_ids: list[str]) -> dict[str, ConversationRecord]:
    return {str(conv.get("thread_id") or ""): record_from_conversation(conv) for conv in _chat_records(thread_ids)}


def chat_record_now(thread_id: str) -> tuple[ConversationRecord, datetime | None] | None:
    from src.repositories import chat_session_repo

    from src.repositories import instance_mirror_repo

    session = chat_session_repo().get_session(thread_id)
    if session is None or getattr(session, "profile", None) or instance_mirror_repo().held_copy("chat", thread_id):
        return None
    for conv in _chat_records([thread_id]):
        record = record_from_conversation(conv)
        if record.thread_id == thread_id and record.has_conversation:
            ready = with_public_host(with_run_ends(with_unattended([record])))[0]
            return ready, _feedback_seen_at(conv.get("feedback_json"))
    return None


def _analyse_step(result: str, record: ConversationRecord, *args: Any, **kwargs: Any) -> Step:
    return Step(decision=result, subject_ids=[record.thread_id])


@brain_step("analyse", _analyse_step)
def analyse_chat_now(record: ConversationRecord, feedback_seen_at: datetime | None, *, deadline: float) -> str:
    cfg = get_session_analysis_config()
    if cfg is None or "chat" not in cfg["corpora"]:
        return "corpus_off"
    if get_memory_config() is None:
        return "memory_off"
    readiness = _chat_readiness([record.thread_id]).get(record.thread_id)
    if readiness == "never":
        return "held"
    if readiness != "ready" or record.delivery_readiness == "wait":
        return "not_ready"
    extractor = session_analysis_extractor(cfg["model"], "session_facets")
    memory_extractor = build_memory_extractor()
    model = extractor_model(extractor) or cfg["model"] or "unknown"
    brain = definitions_for([record])
    result = extract_facets(
        record,
        extractor,
        model=model,
        timeout_s=max(MIN_CALL_BUDGET_S, deadline - time.monotonic()),
        knowledge_signals=True,
        personal_signals=_personal_capture_on(),
        **({} if brain is None else {"brain_definitions": brain.get(record.thread_id, ())}),
    )
    row = result.to_row()
    row["feedback_seen_at"] = feedback_seen_at
    if not session_facets_repo().upsert(row):
        return "newer_stored"
    captured = capture_memory_signals(
        result,
        memory_extractor,
        model=extractor_model(memory_extractor) or model,
        arrived_at=record.conversation_end,
        deadline=deadline,
    )
    improve_at_once(record.source, record.thread_id, captured)
    return "analysed"


def _model_failure_fields(row: dict) -> tuple[str, str]:
    """What the MODEL said about the failure, for Rule 1's negative branch.

    Rule 1 consumes the model's ``failure_type``/``failure_detail``, and the
    sweep has no LLM call to ask again — so it reads them off the row.

    Since migration 0136 the row keeps them verbatim in their own columns,
    untouched by reconciliation. That is the whole answer for any row
    extracted after it, and it is what makes a swept verdict identical to a
    freshly extracted one no matter how often the thumb flips: a POSITIVE
    rating deliberately clears the reconciled failure fields (a successful row
    still labelled ``capability_gap`` contradicts itself), so an up-then-down
    flip would otherwise have nothing left to carry forward.

    ``None`` means the row predates 0136 — genuinely no record — so fall back
    to the reconciled fields, judged by provenance:

    * ``llm_verdict`` stored the model's own type (Rule 5).
    * ``explicit_feedback`` stored either the model's own or Rule 1's
      ``quality_issue`` fallback; re-applying the rule to either is
      idempotent.
    * ``recorded_error`` / ``abrupt_termination`` stored a type
      reconciliation DERIVED, never one the model produced. Feeding that back
      through Rule 1 — which hardcodes ``failure_category="behavioral"`` —
      would store the contradictory ``rate_limit_error`` / ``behavioral``
      pairing, so these fall back to Rule 1's own default instead.
    """
    stored_type = row.get("llm_failure_type")
    if stored_type is not None:
        return stored_type, row.get("llm_failure_detail") or ""
    if row.get("success_signal_source") in ("llm_verdict", "explicit_feedback", "external_outcome"):
        return row.get("failure_type") or "", row.get("failure_detail") or ""
    return "", ""


#: How many times the sweep re-reads a row whose compare-and-set lost a race
#: before giving up on it for this tick. A CAS failure means a concurrent
#: extraction replaced the row between the read and the write; re-reading
#: settles it immediately in every realistic case, and the cap only exists so
#: a pathologically hot conversation cannot spin here.
_RECONCILE_ATTEMPTS = 3


def _advance_feedback_cursor(watermarks, position: tuple[datetime, str]) -> None:
    """Move the feedback cursor forward, never backward.

    Two handlers can genuinely be in flight — the queue dedupes a PENDING key,
    not a running one, and the manual enqueue path has no key at all — and
    each reads its start position once at the top, so completion order is not
    cursor order. A handler that started first can otherwise overwrite
    progress a later one already recorded, replaying a whole window every
    tick and, under recurring overlap, never advancing at all.

    The main walk guards its own watermark exactly like this, on the WHOLE
    keyset pair: two positions can share a timestamp and differ by id, so a
    timestamp-only test would rewind across everything between them. Narrow,
    not airtight — a conditional UPDATE in the repository would close the
    remaining window, but that repo is shared with the push sink and is not
    this change's to redefine.
    """
    current = watermarks.get(FEEDBACK_WATERMARK_NAME)
    if current is None or position >= tuple(current):
        watermarks.set(FEEDBACK_WATERMARK_NAME, position[0], position[1])
    else:
        logger.info(
            "session-facets: feedback cursor already at %s, not rewinding to %s",
            current,
            position,
        )


def _reconcile_one(facets_repo, feedback_repo, thread_id: str, row: dict, feedback) -> bool | None:
    """Apply Rules 1-2 (human thumb, then external outcome) to one stored row.

    ``True`` written, ``False`` nothing to do, ``None`` UNRESOLVED — the row
    kept moving and this thumb has not been shown to be applied anywhere.

    The retry is the point. A failed compare-and-set means a fresh extraction
    replaced the row, and it is tempting to read that as "the newer row
    already reconciled this feedback" — but an extraction that read the
    conversation BEFORE the thumb landed can store a newer ``conversation_end``
    right after this sweep read the old one. That write sails through
    ``upsert``'s guard (a newer conversation_end wins outright; the equal-pair
    downgrade rule does not apply), leaving a verdict that never saw the thumb.
    So a lost race is re-read and re-decided against the row that actually
    won, rather than assumed benign.
    """
    for _ in range(_RECONCILE_ATTEMPTS):
        llm_failure_type, llm_failure_detail = _model_failure_fields(row)
        # Rules 1 and 2 (human thumb, then external outcome) through the one
        # definition `reconcile` itself uses, so the sweep cannot order them
        # differently from a fresh extraction.
        verdict = reconcile_recorded_feedback(
            _feedback_rating(feedback),
            _external_outcome_rating(feedback),
            llm_failure_type,
            llm_failure_detail,
        )
        if verdict is None:
            # Every verdict was withdrawn or unrecognised between the id query
            # and this read. Rules 1-2 no longer apply, and re-deciding rules
            # 3-6 needs the transcript this sweep does not have — so the row
            # is left for the next re-extraction to settle. Resolved, not
            # held: there is no thumb left to lose.
            return False
        already = (
            row.get("task_succeeded"),
            row.get("failure_category"),
            row.get("is_technical_failure"),
            row.get("failure_type") or "",
            row.get("failure_detail") or "",
            row.get("success_signal_source"),
        )
        observed = _feedback_seen_at(feedback)
        stored_seen = row.get("feedback_seen_at")
        # "Same verdict" is NOT "same feedback". A row can already show the
        # right answer while recording an older feedback version — the thumb
        # went down, up, and down again, and only the middle state differs
        # from what is stored. Returning here would leave that stale stamp,
        # and an extraction that snapshotted the intermediate thumbs-up would
        # later clear the repository's freshness guard against it and store
        # the withdrawn verdict. So the stamp has to move even when the
        # verdict does not.
        stamp_is_current = observed is None or (stored_seen is not None and stored_seen >= observed)
        if stamp_is_current and already == (
            verdict.task_succeeded,
            verdict.failure_category,
            verdict.is_technical_failure,
            verdict.failure_type,
            verdict.failure_detail,
            verdict.success_signal_source,
        ):
            # Verdict and feedback version both current — a comment edit, a
            # re-submitted identical thumb, or a re-extraction that saw the
            # feedback and reconciled it inline. Writing would burn a row
            # version (and move `extracted_at`) for no change.
            return False
        if facets_repo.update_reconciliation(
            source="chat",
            thread_id=thread_id,
            expected_conversation_end=row.get("conversation_end"),
            expected_prompt_version=row.get("prompt_version"),
            extracted_at=datetime.now(UTC),
            task_succeeded=verdict.task_succeeded,
            failure_type=verdict.failure_type,
            failure_detail=verdict.failure_detail,
            failure_category=verdict.failure_category,
            is_technical_failure=verdict.is_technical_failure,
            success_signal_source=verdict.success_signal_source,
            feedback_seen_at=observed,
        ):
            return True
        # Lost the race — re-read BOTH the row and its feedback and decide
        # again against whatever is stored now.
        fresh = facets_repo.rows_for_threads("chat", [thread_id])
        row = fresh.get(thread_id)
        if row is None:
            # The row went away entirely (a retention prune, a corpus reset).
            # There is nothing to reconcile and nothing to come back for.
            return False
        feedback = feedback_repo.list_for_sessions([thread_id]).get(thread_id)
    return None


def _sweep_feedback_updates(*, facets_repo, feedback_repo, watermarks) -> int:
    """Re-decide stored verdicts for conversations whose feedback moved.

    Runs after the main walk, on every tick — including one where the walk
    found nothing, which is the STEADY STATE and exactly when late feedback
    needs catching. Returns the number of rows actually rewritten.

    **Reconciled in place, never re-extracted.** ``reconcile``'s Rules 1-2
    return before rules 3-6 are reached, so a conversation with a rating
    derives its whole verdict from the rating plus at most the model's
    ``failure_type``/``failure_detail`` — both already stored on the row. The
    transcript has not changed; only the feedback has. Re-extracting would
    pay for a full LLM call to change a six-column verdict, so this makes NO
    llm call at all and the tick budget above does not apply to it.

    **Only a stored ``llm_verdict`` row's failure fields are the model's.**
    A row decided by Rule 3 stores a failure_type reconciliation DERIVED
    (``rate_limit_error``), not one the model produced. Feeding that back
    through Rule 1 — which hardcodes ``failure_category="behavioral"`` —
    would store ``rate_limit_error`` / ``behavioral``, the same
    self-contradictory pairing Rule 5's ``_TECHNICAL_FAILURE_TYPES``
    classification exists to prevent. So the carry-forward is conditioned on
    the stored provenance, and anything else falls back to Rule 1's own
    ``quality_issue`` default.

    Unlike the export sink's sweep there is deliberately **no settle-window
    skip**. That one rebuilds a full transcript, so exporting a session
    mid-turn would ship a half-written conversation; this one touches no
    transcript at all. A mid-turn session's ``conversation_end`` will move,
    the main walk will re-extract it, and that extraction reads
    ``feedback_json`` and reaches Rule 1 on its own — so a swept verdict is
    at worst redundant, never wrong.
    """
    watermark = watermarks.get(FEEDBACK_WATERMARK_NAME)
    if watermark is None:
        since, after = _EPOCH, None
    else:
        watermark_ts, watermark_cursor_id = watermark
        since = watermark_ts
        # "-" is the no-keyset sentinel written when a window is exhausted,
        # mirroring the export sink's own encoding.
        after = None if watermark_cursor_id == "-" else (watermark_ts, watermark_cursor_id)
    until = datetime.now(UTC) - FEEDBACK_VISIBILITY_LAG
    if not since < until:
        return 0

    rows = feedback_repo.session_ids_updated_between(since, until, limit=FEEDBACK_SWEEP_LIMIT + 1, after=after)
    has_more = len(rows) > FEEDBACK_SWEEP_LIMIT
    rows = rows[:FEEDBACK_SWEEP_LIMIT]
    if not rows:
        _advance_feedback_cursor(watermarks, (until, "-"))
        return 0

    # EVERY scanned id is reconciled — including one this tick just extracted.
    # Skipping those looks right (their record carried the feedback visible
    # when the page was read, so re-deciding is usually redundant) and is a
    # data-loss bug: a thumb landing AFTER that read but before this scan is
    # in neither the record nor, once skipped, the sweep — while the
    # watermark still advances past it. Nothing would revisit the
    # conversation afterwards, because `conversation_end` never moved and the
    # next window opens after the feedback just stepped over. The redundant
    # case costs nothing anyway: the verdict matches what is stored, and the
    # equality check below skips the write.
    session_ids = [sid for sid, _updated_at in rows]
    stored = facets_repo.rows_for_threads("chat", session_ids) if session_ids else {}
    feedback_by_session = feedback_repo.list_for_sessions(list(stored)) if stored else {}

    refreshed = 0
    unresolved: list[str] = []

    # A scanned conversation with NO facet row is not automatically done. Its
    # first extraction may be in flight right now, holding a pre-feedback
    # record whose insert cannot be ordered against anything. Bounded by
    # PENDING_EXTRACTION_GRACE so a conversation that will never be extracted
    # cannot pin the cursor.
    pending_cutoff = datetime.now(UTC) - PENDING_EXTRACTION_GRACE
    for session_id, updated_at in rows:
        if session_id in stored:
            continue
        if updated_at > pending_cutoff:
            unresolved.append(session_id)
        else:
            logger.info(
                "session-facets: chat/%s still has no facets %s after its feedback; moving on",
                session_id,
                PENDING_EXTRACTION_GRACE,
            )

    for thread_id, row in stored.items():
        outcome = _reconcile_one(
            facets_repo,
            feedback_repo,
            thread_id,
            row,
            feedback_by_session.get(thread_id),
        )
        if outcome is None:
            unresolved.append(thread_id)
        elif outcome:
            refreshed += 1

    if unresolved:
        # Hold the cursor. A row that kept moving under us has NOT been shown
        # to carry this thumb, and feedback moves neither freshness field —
        # so stepping past it would lose it permanently, which is the whole
        # defect this sweep exists to prevent. Re-reading the same window next
        # tick is cheap: everything already reconciled compares equal and
        # writes nothing.
        logger.info(
            "session-facets: %d conversation(s) still being extracted; holding the feedback cursor",
            len(unresolved),
        )
        return refreshed

    # A full page advances only to the last row actually SCANNED, so a
    # feedback burst wider than the cap resumes there next tick instead of
    # jumping to `until` and silently dropping the remainder. Same resume
    # shape as the main walk's own.
    if has_more:
        _advance_feedback_cursor(watermarks, (rows[-1][1], rows[-1][0]))
    else:
        _advance_feedback_cursor(watermarks, (until, "-"))
    return refreshed


def _iter_chat_conversations(
    *, since: datetime | None, cursor: str | None, limit: int
) -> list[tuple[dict, tuple[datetime, str]]]:
    """One page of conversation-export records, oldest first, each paired
    with the keyset position it was built from.

    Split out so the tests above can exercise the mapping and the guard
    clauses without a database. Assembles the same repo bundle the push sink
    builds in ``app/worker/kinds_conversation_export.py::_repo_bundle`` —
    mirrored here rather than duplicated by hand.

    Returns ``(record, key)`` pairs rather than bare records: ``key`` is
    ``iter_conversations``'s own ``(last_message_at, id)`` keyset position
    and is the ONLY safe thing to persist as a watermark (see the module
    docstring). ``cursor`` is the encoded form of the stored watermark,
    handed straight back so the resume uses the same strict ``>`` keyset
    clause an in-run page turn uses.

    ``iter_conversations`` takes ``content_mode`` on the *bundle*, not as a
    call kwarg, and requires a real ``until`` (it is compared directly in
    SQL — ``last_message_at < :until`` — so ``None`` would silently match no
    rows at all rather than meaning "unbounded"). This driver always reads
    ``content_mode="full"``: facet extraction is an internal read, not a
    delivery to an external destination, so it is not subject to
    ``observability.content_export``'s pseudonymization policy the way the
    conversation-export push sink is.

    ``until`` lags by the shared ``SETTLE_WINDOW`` for the same reason the
    push sink's does: a session whose ``last_message_at`` is seconds old may
    still be mid-turn, and extracting half a conversation costs a paid LLM
    call, scores it as incomplete, and buys a second call the moment the
    reply lands and ``conversation_end`` moves. One tick later is free.

    Only ONE page is fetched per call (never an internal multi-page walk):
    ``limit`` is ``session_analysis.max_conversations_per_run``, and the
    module docstring's budget reasoning is exactly about not letting one
    tick fan out over an unbounded number of blocking LLM calls. A page
    that comes back full (more rows exist past ``limit``) is simply picked
    up by a later tick once the watermark advances past this one.
    """
    from app.instance_config import session_analysis_quiet_minutes
    from app.worker.kinds_conversation_export import _repo_bundle
    from src.conversation_export import SETTLE_WINDOW, ConversationExportRepoBundle, iter_conversations

    bundle = ConversationExportRepoBundle(content_mode="full", **_repo_bundle())
    quiet = max(SETTLE_WINDOW, timedelta(minutes=session_analysis_quiet_minutes()))
    records, _next_cursor, keys = iter_conversations(
        bundle,
        since=since or _EPOCH,
        until=datetime.now(UTC) - quiet,
        limit=limit,
        cursor=cursor,
        typed_only=True,
    )
    return list(zip(records, keys))


__all__ = [
    "FEEDBACK_WATERMARK_NAME",
    "WATERMARK_NAME",
    "walk_watermark_name",
    "record_from_conversation",
    "run_session_facets",
]
