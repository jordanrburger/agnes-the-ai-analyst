"""UsageProcessor — extracts skill / agent / tool invocation events from
Claude Code session jsonls. See Phase A.3 of platform-telemetry epic."""

from __future__ import annotations

import logging
from pathlib import Path

import duckdb

from services.session_pipeline.contract import ProcessorResult
from services.session_pipeline.lib import parse_jsonl
from services.session_processors.telemetry_merge import hand_off_to_store
from services.session_processors.usage_lib import (
    PROCESSOR_SURFACE,
    TOKEN_COLUMNS,
    USAGE_PROCESSOR_VERSION,
    MarketplaceItemLookup,
    compute_summary,
    is_chat_export,
    iter_events,
    iter_turn_usage,
    load_marketplace_item_lookup,
    usage_event_rows,
)
from src.product_events import emit as product_events
from src.repositories import (
    usage_repo,
    usage_turns_repo,
    use_pg,
    users_repo,
)

logger = logging.getLogger(__name__)

#: One DEBUG line per process when the app-state backend cannot hold turns.
#: `usage_turns` is PG-only (A3 PG-first ratchet), and the processor runs per
#: session — logging the skip every time would drown the tick's own output on
#: a DuckDB instance where the condition is permanent, not an incident.
_logged_turns_unavailable = False

#: Chat exports. Their turns are written live by the chat manager at message
#: persist (with cache tokens the export itself does not carry), so emitting
#: here would mint a second, differently-keyed copy of every one of them.
_CHAT_SESSION_PREFIX = "chat-"


def turn_surface(turns: list[dict]) -> str:
    if any(isinstance(turn, dict) and turn.get("client") == "codex" for turn in turns):
        return "codex"
    return PROCESSOR_SURFACE


def _session_owner(user_id: str | None, username: str) -> dict | None:
    if user_id:
        return users_repo().get_by_id(user_id)
    if "@" in (username or ""):
        return users_repo().get_by_email_ci(username.strip().lower())
    return None


def _record_session_ended(
    summary: dict,
    *,
    turns: list[dict],
    session_key: str,
    session_id: str,
    user_id: str | None,
    username: str,
) -> None:
    try:
        if summary.get("ended_at") is None or is_chat_export(session_key, session_id):
            return
        if not product_events.enabled():
            return
        product_events.record(
            "session.ended",
            actor=_session_owner(user_id, username),
            actor_kind="system",
            occurred_at=summary["ended_at"],
            object_id=session_id,
            client_kind="cli",
            client_name=turn_surface(turns),
            duration_ms=(summary.get("active_seconds") or 0) * 1000,
            source_ref=("usage_session", session_key),
            upsert=True,
            attrs={
                "turns": summary.get("user_messages"),
                "tool_calls": summary.get("tool_calls"),
                "tool_errors": summary.get("tool_errors"),
                "mcp_calls": summary.get("mcp_calls"),
                "model": summary.get("primary_model"),
                "origin": summary.get("origin"),
                "tokens_in": summary.get("input_tokens"),
                "tokens_out": summary.get("output_tokens"),
            },
        )
    except Exception:
        logger.warning("usage processor: could not record the session event for %s", session_key, exc_info=True)


class UsageProcessor:
    name: str = "usage"
    cadence_minutes: int = 10
    #: Bumping USAGE_PROCESSOR_VERSION invalidates every session's
    #: ``session_processor_state`` row (the runner records the version inside
    #: the stored hash), so existing files re-process once and backfill
    #: whatever the new version added — the behavior the version-bump comments
    #: in src/db.py have always assumed.
    version: int = USAGE_PROCESSOR_VERSION

    def __init__(self) -> None:
        self._lookup: MarketplaceItemLookup | None = None

    def begin_run(self) -> None:
        try:
            self._lookup = load_marketplace_item_lookup()
        except Exception:
            logger.warning("usage processor: marketplace lookup snapshot failed, loading per session", exc_info=True)
            self._lookup = None

    def process_session(
        self,
        session_path: Path,
        username: str,
        session_key: str,
        conn: duckdb.DuckDBPyConnection,
        *,
        user_id: str | None = None,
    ) -> ProcessorResult:
        turns = parse_jsonl(session_path)
        handed_off = hand_off_to_store(session_key, session_path.name, user_id, turns)
        if handed_off:
            return ProcessorResult(items_count=handed_off)
        session_id = session_key
        for t in turns:
            sid = t.get("sessionId")
            if sid:
                session_id = sid
                break
        events = list(iter_events(turns, chat_origin=is_chat_export(session_key, str(session_id))))

        rows = usage_event_rows(
            events,
            session_id=session_id,
            session_file=session_key,
            username=username,
            user_id=user_id,
            lookup=self._lookup or load_marketplace_item_lookup(),
        )

        summary = compute_summary(turns, rows)
        summary["session_file"] = session_key
        summary["username"] = username
        summary["user_id"] = user_id
        # Override session_id with the resolved one
        if not summary.get("session_id"):
            summary["session_id"] = session_id

        repo = usage_repo()
        n_written = repo.replace_session_events(session_key, rows, processor_version=USAGE_PROCESSOR_VERSION)
        # Before the summary write: for a chat session this step is what puts
        # the cache totals INTO the summary being written.
        n_turns = self._record_turns(
            turns,
            session_key=session_key,
            session_id=session_id,
            user_id=user_id,
            summary=summary,
        )
        repo.upsert_summary(summary, processor_version=USAGE_PROCESSOR_VERSION)
        _record_session_ended(
            summary,
            turns=turns,
            session_key=session_key,
            session_id=str(session_id),
            user_id=user_id,
            username=username,
        )

        logger.info(
            "usage processor: %d events, %d turns written for session %s",
            n_written,
            n_turns,
            session_key,
        )
        return ProcessorResult(items_count=len(rows))

    def _record_turns(
        self,
        turns: list[dict],
        *,
        session_key: str,
        session_id: str,
        user_id: str | None,
        summary: dict,
    ) -> int:
        """Store one ``usage_turns`` row per assistant turn; return how many
        were new.

        Three behaviours, in order:

        1. **No Postgres, nothing to do.** ``usage_turns`` is PG-only (A3
           PG-first ratchet), so on a DuckDB app-state instance the session
           summary remains the finest grain available. The guard is what keeps
           ``RequiresPostgresBackend`` from turning a working summary pipeline
           into a per-session crash.
        2. **Chat exports emit nothing.** Their turns already exist — written
           live at message persist, and carrying cache tokens the export
           itself never had. Instead of duplicating them, the summary being
           written adopts their cache totals, so ``agnes_sessions`` and
           ``agnes_turns`` report the same numbers for a chat session.
        3. **Everything else emits its turns**, idempotently: the unique
           ``(session_file, turn_uuid)`` key means a re-process of a grown
           session adds only the turns that are actually new.

        Never raises. A telemetry table that is unreachable (or a schema not
        yet migrated) must not stop the session summary — the coarser signal
        every usage surface already depends on — from being written. The next
        content change, or an operator reprocess, retries the write for free.
        """
        global _logged_turns_unavailable

        if not use_pg():
            if not _logged_turns_unavailable:
                _logged_turns_unavailable = True
                logger.debug(
                    "usage processor: per-turn token rows need the Postgres app-state "
                    "backend; recording session-grain summaries only"
                )
            return 0

        try:
            repo = usage_turns_repo()
            basename = session_key.rsplit("/", 1)[-1]
            if basename.startswith(_CHAT_SESSION_PREFIX):
                # Look the live rows up by BASENAME, not by session_key: the
                # chat manager writes its turns as they happen, keyed
                # `chat-<chat_id>.jsonl`, while this pipeline keys a session by
                # `<dir_name>/<filename>` because the directory is what carries
                # the uploading identity. Joining on the pipeline's key would
                # silently find nothing and leave every chat session reading
                # zero cache tokens — the exact bug this overlay exists to fix.
                totals = repo.cache_totals_for_session_file(basename)
                # Only overlay when live rows exist: an empty result is "no
                # turns recorded yet", not "this session cached nothing", and
                # writing its zeros would erase whatever the export carried.
                if totals["cache_read_tokens"] or totals["cache_creation_tokens"]:
                    summary["cache_read_tokens"] = totals["cache_read_tokens"]
                    summary["cache_creation_tokens"] = totals["cache_creation_tokens"]
                return 0

            surface = turn_surface(turns)
            rows = [
                {
                    **turn,
                    "session_file": session_key,
                    "session_id": session_id,
                    "user_id": user_id,
                    "surface": surface,
                    "processor_version": USAGE_PROCESSOR_VERSION,
                }
                for turn in iter_turn_usage(turns)
            ]
            written = repo.supersede_for_session_file(
                session_key,
                rows,
                surface=surface,
                processor_version=USAGE_PROCESSOR_VERSION,
                user_id=user_id,
            )
            elsewhere = set(written["elsewhere"])
            if elsewhere:
                for row in rows:
                    if row["turn_uuid"] in elsewhere:
                        for column in TOKEN_COLUMNS:
                            summary[column] -= row[column]
                logger.info(
                    "usage processor: %d turns of session %s are recorded under another session of the user",
                    len(elsewhere),
                    session_key,
                )
            if written["removed"]:
                logger.info(
                    "usage processor: removed %d turn rows an older processor version wrote for %s",
                    written["removed"],
                    session_key,
                )
            return written["inserted"]
        except Exception:
            logger.warning(
                "usage processor: could not record per-turn tokens for %s (summary still written)",
                session_key,
                exc_info=True,
            )
            return 0
