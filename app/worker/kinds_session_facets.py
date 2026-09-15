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

The job is registered unconditionally and no-ops when the feature is off,
when the chat corpus is excluded, or on a DuckDB-backed instance — so a
stray or manual enqueue on an instance that never turned this on is harmless.
"""

from __future__ import annotations

import logging
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import fields
from datetime import UTC, datetime
from typing import Any

from app.instance_config import get_session_analysis_config
from src.observability.llm_context import current_llm_context, llm_context
from src.repositories import export_watermarks_repo, session_facets_repo
from src.repository_errors import RequiresPostgresBackend
from src.session_analysis.extract import FacetExtractionError, extract_facets
from src.session_analysis.llm_model import extractor_model
from src.session_analysis.prompt import clip_transcript
from src.session_analysis.record import PROMPT_VERSION, ConversationRecord, Message

logger = logging.getLogger(__name__)

#: Sink name in ``export_watermarks``. Distinct from the push sink's own
#: names so the two walk independently.
WATERMARK_NAME = "session_facets"

#: Wall-clock budget for one tick. The LIGHT lane lease is 300s and the
#: worker heartbeats, so overrunning is survivable rather than fatal — but
#: this module makes one blocking network call per conversation and the
#: per-run cap can be 500 of them. Two prior incidents in this codebase come
#: from exactly that shape (see the budget notes in
#: ``services/session_pipeline/runner.py`` and
#: ``services/session_processors/verification.py``), so the tick stops on
#: time and the watermark simply does not advance. The next tick re-fetches
#: the same page, finds the completed ones cached, and finishes the rest.
TICK_BUDGET_SECONDS = 240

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


def _feedback_rating(feedback: Any) -> int | None:
    """Single rating for the conversation, pessimistic when mixed.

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
        if not isinstance(f, dict):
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
        Message(role=str(m.get("role") or ""), content=str(m.get("content") or ""))
        for m in raw_messages
        if isinstance(m, dict)
    )
    transcript = clip_transcript("\n".join(f"{m.role}: {m.content}" for m in messages if m.content))

    # ``tool_name``, not ``name`` — the exported ``tool_calls_json`` entry
    # shape (``src/conversation_export.py::_tool_calls_from_parts``) is
    # ``{"turn_id", "tool_name", "input", "output", "is_error",
    # "started_at"}``. ``is_error`` genuinely is the real key on both sides.
    tool_calls = conv.get("tool_calls_json") or []
    tool_names = tuple(str(t.get("tool_name") or "unknown") for t in tool_calls if isinstance(t, dict))
    tool_errors = sum(1 for t in tool_calls if isinstance(t, dict) and t.get("is_error"))

    prompt_tokens = conv.get("total_prompt_tokens") or 0
    completion_tokens = conv.get("total_completion_tokens") or 0
    total_tokens = (prompt_tokens + completion_tokens) or None

    last_run_status = conv.get("last_run_status")
    error_types = tuple(str(e) for e in (conv.get("error_types") or []) if e)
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
        # ``reconcile.py``'s Rule 2 would do to it).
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
        last_run_status=last_run_status,
        error_types=error_types,
        explicit_feedback_rating=_feedback_rating(conv.get("feedback_json")),
        total_tokens=total_tokens,
        total_cost=conv.get("total_cost"),
        primary_model=conv.get("primary_model"),
    )


def _skipped(reason: str) -> dict:
    return {"status": "skipped", "reason": reason, "processed": 0}


def _resolve_ai_config(model: str | None) -> dict | None:
    """The ``ai:`` config to hand ``create_extractor_from_env_or_config``.

    Mirrors ``services/session_processors/facets.py::build_facets_processor``
    (Task 8) — the established, already-working pattern for this exact
    problem. Passing a bare ``{"model": model}`` (no ``provider``/``api_key``)
    takes ``create_extractor``'s config branch and raises ``ValueError``
    unconditionally, which broke this driver whenever an operator pinned
    ``session_analysis.model`` — the documented, intended cost control for
    this feature, so the recommended configuration was exactly what broke
    it. Loading the instance's real ``ai:`` block and overlaying the pinned
    model onto it (only when both exist) keeps the operator's own
    provider/api-key intact; returning ``None`` when there is no ``ai:``
    block (or config loading itself fails for any reason) lets the caller's
    own env-var fallback chain run instead of forcing the config branch with
    an incomplete dict.
    """
    try:
        from app.instance_config import load_instance_config

        try:
            instance_config = load_instance_config()
        except (ValueError, FileNotFoundError):
            instance_config = {}
        ai_config = instance_config.get("ai") if instance_config else None
        if model and ai_config:
            ai_config = {**ai_config, "model": model}
        return ai_config
    except Exception:
        return None


def run_session_facets(payload: dict) -> dict:
    """One tick: walk unprocessed chat conversations, extract, upsert, advance.

    Returns a summary dict; never raises for an expected off-state, because
    a disabled feature is not a job failure.
    """
    cfg = get_session_analysis_config()
    if cfg is None:
        return _skipped("session_analysis disabled")
    if "chat" not in cfg["corpora"]:
        return _skipped("chat corpus not enabled")

    try:
        facets_repo = session_facets_repo()
        watermarks = export_watermarks_repo()
    except RequiresPostgresBackend:
        # DuckDB app-state instance: this feature does not exist there.
        return _skipped("requires the Postgres app-state backend")

    from connectors.llm import create_extractor_from_env_or_config

    ai_config = _resolve_ai_config(cfg["model"])
    extractor = create_extractor_from_env_or_config(ai_config)
    # Read the model back OFF THE EXTRACTOR, never off cfg. When there is no
    # `ai:` block, `create_extractor_from_env_or_config` falls back to an
    # env-credential extractor pinned to its own DEFAULT_MODEL and silently
    # ignores `session_analysis.model` — trusting cfg here would stamp every
    # `session_facets` row (and the llm_calls provenance beside it) with a
    # model that never ran, which is worse than the pin not applying.
    model = extractor_model(extractor) or cfg["model"] or "unknown"
    if cfg["model"] and model != cfg["model"]:
        logger.warning(
            "session_analysis.model=%r could not be applied: no `ai:` block in "
            "instance.yaml, so the LLM was built from environment credentials "
            "on %r. Add an `ai:` block to pin the model.",
            cfg["model"],
            model,
        )

    from src.conversation_export import encode_cursor

    cached = facets_repo.get_cache_keys("chat")
    watermark = watermarks.get(WATERMARK_NAME)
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
    raw_page = _iter_chat_conversations(
        since=since,
        cursor=start_cursor,
        limit=cfg["max_conversations_per_run"],
    )
    if not raw_page:
        return {"status": "ok", "processed": 0, "failed": 0, "skipped_cached": 0}

    # The keyset position of the LAST row on the page — taken from the raw
    # page, before the thread-id filter below, so a trailing row this driver
    # cannot map is stepped over rather than re-fetched on every tick.
    last_key = raw_page[-1][1]

    page = [record_from_conversation(conv) for conv, _key in raw_page]
    page = [r for r in page if r.thread_id]

    # Cached rows are keyed (conversation_end, prompt_version): a prompt
    # change must reprocess the backlog, not be skipped by a matching end.
    candidates = [
        r
        for r in page
        if cached.get(r.thread_id) != (r.conversation_end, PROMPT_VERSION)
    ]

    deadline = time.monotonic() + TICK_BUDGET_SECONDS
    processed = 0
    failed = 0
    exhausted = False

    def _one(record):
        """Extract and store one conversation. Returns True on a stored row.

        The deadline gates STARTING work, not finishing it: a call already in
        flight runs to completion, and exiting the executor block waits for
        it. So the tick's real ceiling is the budget plus one extraction's
        worst case — the provider client's own timeout times MAX_RETRIES=3
        with exponential backoff — across at most ``max_concurrent`` calls
        that started just under the wire. The LLM protocol
        (``connectors/llm/base.py``) exposes no per-call timeout to tighten
        this without changing every consumer of it. The overrun is survivable
        rather than fatal because the LIGHT lane's lease is heartbeat-
        protected, so a long tick extends the lease instead of losing it.
        """
        if time.monotonic() >= deadline:
            return None
        try:
            result = extract_facets(record, extractor, model=model)
        except FacetExtractionError:
            # One bad conversation must not abort the tick.
            logger.warning("session-facets: extraction failed for chat/%s", record.thread_id)
            return False
        facets_repo.upsert(result.to_row())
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
    parent_labels = {
        f.name: getattr(current_llm_context(), f.name) for f in fields(current_llm_context())
    }

    def _one_in_context(record):
        with llm_context(**parent_labels):
            return _one(record)

    with ThreadPoolExecutor(max_workers=cfg["max_concurrent"]) as pool:
        for outcome in pool.map(_one_in_context, candidates):
            if outcome is None:
                exhausted = True
            elif outcome:
                processed += 1
            else:
                failed += 1

    # Advance ONLY when the whole page was attempted AND every attempt stored
    # a row. Two distinct ways to lose a conversation permanently, both fixed
    # by the same guard:
    #
    #   * never attempted (budget exhausted) — nothing brings it back, since
    #     the walk only ever moves forward;
    #   * attempted and FAILED — a failed extraction writes no cache row, but
    #     that absence cannot pull an already-passed session back into a later
    #     keyset page either. Advancing here would turn a transient provider
    #     error into a permanent gap in the aggregate.
    #
    # Holding the watermark re-reads the same page next tick, which is cheap:
    # the conversations that DID succeed are now cached and skipped without an
    # LLM call, so only the failures are retried.
    if not exhausted and failed == 0:
        watermarks.set(WATERMARK_NAME, last_key[0], last_key[1])

    return {
        "status": "ok",
        "processed": processed,
        "failed": failed,
        "skipped_cached": len(page) - len(candidates),
        "budget_exhausted": exhausted,
    }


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
    from app.worker.kinds_conversation_export import _repo_bundle
    from src.conversation_export import SETTLE_WINDOW, ConversationExportRepoBundle, iter_conversations

    bundle = ConversationExportRepoBundle(content_mode="full", **_repo_bundle())
    records, _next_cursor, keys = iter_conversations(
        bundle,
        since=since or _EPOCH,
        until=datetime.now(UTC) - SETTLE_WINDOW,
        limit=limit,
        cursor=cursor,
    )
    return list(zip(records, keys))


__all__ = [
    "WATERMARK_NAME",
    "record_from_conversation",
    "run_session_facets",
]
