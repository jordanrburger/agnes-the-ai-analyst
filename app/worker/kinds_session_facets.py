"""Chat-corpus driver — facet extraction over ``chat_sessions``.

A worker job rather than a ``SessionProcessor``: chat conversations are rows
in Postgres, not files on disk, so the walk is a keyset page over
``conversation_export.iter_conversations`` — the same assembly the push sink
uses, reused rather than reimplemented — resuming from a durable watermark in
the existing ``export_watermarks`` table under its own sink name.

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
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any

from app.instance_config import get_session_analysis_config
from src.repositories import export_watermarks_repo, session_facets_repo
from src.repository_errors import RequiresPostgresBackend
from src.session_analysis.extract import FacetExtractionError, extract_facets
from src.session_analysis.prompt import MAX_TRANSCRIPT_CHARS
from src.session_analysis.record import ConversationRecord, Message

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
    """
    if not isinstance(feedback, list) or not feedback:
        return None
    ratings = [f.get("rating") for f in feedback if isinstance(f, dict) and isinstance(f.get("rating"), int)]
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
    transcript = "\n".join(f"{m.role}: {m.content}" for m in messages if m.content)[:MAX_TRANSCRIPT_CHARS]

    tool_calls = conv.get("tool_calls_json") or []
    tool_names = tuple(str(t.get("name") or "unknown") for t in tool_calls if isinstance(t, dict))
    tool_errors = sum(1 for t in tool_calls if isinstance(t, dict) and t.get("is_error"))

    prompt_tokens = conv.get("total_prompt_tokens") or 0
    completion_tokens = conv.get("total_completion_tokens") or 0
    total_tokens = (prompt_tokens + completion_tokens) or None

    error_types = conv.get("error_types") or []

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
        last_run_status=conv.get("last_run_status"),
        error_types=tuple(str(e) for e in error_types if e),
        explicit_feedback_rating=_feedback_rating(conv.get("feedback_json")),
        total_tokens=total_tokens,
        total_cost=conv.get("total_cost"),
        primary_model=conv.get("primary_model"),
    )


def _skipped(reason: str) -> dict:
    return {"status": "skipped", "reason": reason, "processed": 0}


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

    extractor = create_extractor_from_env_or_config({"model": cfg["model"]} if cfg["model"] else None)
    model = cfg["model"] or "unknown"

    cached = facets_repo.get_cache_keys("chat")
    cursor = watermarks.get(WATERMARK_NAME)
    since = cursor[0] if cursor else None

    # Materialise the page BEFORE processing. The watermark must reflect
    # where the page ended, which is a property of the ordered page, not of
    # whichever worker happened to finish last.
    page = [
        record_from_conversation(c)
        for c in _iter_chat_conversations(since=since, limit=cfg["max_conversations_per_run"])
    ]
    page = [r for r in page if r.thread_id]
    if not page:
        return {"status": "ok", "processed": 0, "failed": 0, "skipped_cached": 0}

    last_seen = next((r for r in reversed(page) if r.conversation_end is not None), None)
    candidates = [r for r in page if not (r.thread_id in cached and cached[r.thread_id] == r.conversation_end)]

    deadline = time.monotonic() + TICK_BUDGET_SECONDS
    processed = 0
    failed = 0
    exhausted = False

    def _one(record):
        """Extract and store one conversation. Returns True on a stored row."""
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

    with ThreadPoolExecutor(max_workers=cfg["max_concurrent"]) as pool:
        for outcome in pool.map(_one, candidates):
            if outcome is None:
                exhausted = True
            elif outcome:
                processed += 1
            else:
                failed += 1

    # Advance ONLY when the whole page was attempted. Advancing past a
    # conversation that was never tried would drop it permanently — a
    # failed extraction is retried when the conversation next changes, but
    # an unvisited one has nothing to trigger a revisit.
    if last_seen is not None and not exhausted:
        watermarks.set(WATERMARK_NAME, last_seen.conversation_end, last_seen.thread_id)

    return {
        "status": "ok",
        "processed": processed,
        "failed": failed,
        "skipped_cached": len(page) - len(candidates),
        "budget_exhausted": exhausted,
    }


def _iter_chat_conversations(*, since: datetime | None, limit: int) -> Iterator[dict]:
    """Yield one page of conversation-export records, oldest first.

    Split out so the tests above can exercise the mapping and the guard
    clauses without a database. Assembles the same repo bundle the push sink
    builds in ``app/worker/kinds_conversation_export.py::_repo_bundle`` —
    mirrored here rather than duplicated by hand.

    ``iter_conversations`` takes ``content_mode`` on the *bundle*, not as a
    call kwarg, and requires a real ``until`` (it is compared directly in
    SQL — ``last_message_at < :until`` — so ``None`` would silently match no
    rows at all rather than meaning "unbounded"). This driver always reads
    ``content_mode="full"``: facet extraction is an internal read, not a
    delivery to an external destination, so it is not subject to
    ``observability.content_export``'s pseudonymization policy the way the
    conversation-export push sink is.

    Only ONE page is fetched per call (never an internal multi-page walk):
    ``limit`` is ``session_analysis.max_conversations_per_run``, and the
    module docstring's budget reasoning is exactly about not letting one
    tick fan out over an unbounded number of blocking LLM calls. A page
    that comes back full (more rows exist past ``limit``) is simply picked
    up by a later tick once the watermark advances past this one.
    """
    from app.worker.kinds_conversation_export import _repo_bundle
    from src.conversation_export import ConversationExportRepoBundle, iter_conversations

    bundle = ConversationExportRepoBundle(content_mode="full", **_repo_bundle())
    records, _next_cursor, _keys = iter_conversations(
        bundle,
        since=since or _EPOCH,
        until=datetime.now(UTC),
        limit=limit,
    )
    yield from records


__all__ = [
    "WATERMARK_NAME",
    "record_from_conversation",
    "run_session_facets",
]
