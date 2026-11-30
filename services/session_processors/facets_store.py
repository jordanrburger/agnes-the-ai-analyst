from __future__ import annotations

import logging
import time
from concurrent.futures import ThreadPoolExecutor
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from services.session_pipeline.contract import TICK_DEADLINE, ProcessorResult, SessionNotSettled
from services.session_pipeline.runner import _DEFAULT_TIME_BUDGET_SECONDS, run_processor
from services.session_processors.facets import FacetsProcessor, record_from_turns
from src.corporate_memory.brain_links import definitions_for_record
from src.repositories import (
    client_sessions_repo,
    session_facets_repo,
    session_processor_state_repo,
    use_pg,
    users_repo,
)
from src.service_accounts import is_system_identity
from src.session_analysis.extract import MIN_CALL_BUDGET_S, rendered_prompt_hash
from src.session_analysis.record import ConversationRecord, facets_prompt_version
from src.session_telemetry.legacy_turns import legacy_turns

logger = logging.getLogger(__name__)

LEDGER_NAME = "facets-store"
QUIET_PERIOD = timedelta(minutes=30)
_FAILED_PREFIX = "failed:"
_TEXT_MARK = "#t"
_COUNTERS = ("scanned", "processed", "skipped", "skipped_unchanged", "capped", "errors", "items_extracted")
_LOGGING_OFF_PLACEHOLDERS = frozenset({"<REDACTED>", "[REDACTED]"})
_CLAIMED_BY_CLIENT = "client"


def _logged(row: Mapping[str, Any]) -> Mapping[str, Any]:
    content = row.get("content")
    if not isinstance(content, str) or content.strip() not in _LOGGING_OFF_PLACEHOLDERS:
        return row
    attrs = {key: value for key, value in (row.get("attrs") or {}).items() if key != "command_name"}
    return {**row, "content": None, "attrs": attrs}


def record_from_store(session: Mapping[str, Any], rows: Sequence[Mapping[str, Any]]) -> ConversationRecord:
    turns = legacy_turns(
        [_logged(row) for row in rows],
        client_session_id=session["client_session_id"],
        include_agents=False,
        client=session["client"],
    )
    return record_from_turns(turns, thread_id=session["client_session_id"], user_id=session["owner_user_id"])


def _fingerprint(session: Mapping[str, Any]) -> str:
    return f"r{session['revision']}:{session['owner_user_id']}"


def ledger_fingerprint(stored: str | None) -> tuple[int | None, str, str | None]:
    head, _, rest = (stored or "").partition(":")
    version, value = (int(head[1:]), rest) if head[:1] == "v" and head[1:].isdigit() else (None, stored or "")
    fingerprint, mark, text = value.partition(_TEXT_MARK)
    return version, fingerprint, text if mark else None


def _renders_as(session: Mapping[str, Any], text: str, version: int) -> bool:
    stored_version, fingerprint, stored_text = ledger_fingerprint(session.get("analysed_as"))
    return (
        stored_version is not None
        and stored_version >= version
        and stored_text == text
        and fingerprint.startswith("r")
        and fingerprint.partition(":")[2] == session["owner_user_id"]
    )


def _analyse_store(
    processor: FacetsProcessor, session: Mapping[str, Any], store: Any, fingerprint: str
) -> tuple[ProcessorResult, str, bool]:
    record = record_from_store(session, store.events(session["id"]))
    brain_definitions = definitions_for_record(record)
    text = rendered_prompt_hash(
        record,
        knowledge_signals=processor.knowledge_signals,
        model=processor.model,
        owner_source=session.get("owner_source"),
        brain_definitions=brain_definitions,
    )
    analysed_as = f"{fingerprint}{_TEXT_MARK}{text}"
    facets = session_facets_repo()
    stored = (
        facets.rows_for_threads("analyst", [record.thread_id]).get(record.thread_id)
        if _renders_as(session, text, processor.version)
        and not store.private_session_of(session["owner_user_id"], [session["client_session_id"]])
        else None
    )
    if stored is not None and stored["user_id"] == session["owner_user_id"]:
        if record.conversation_end is not None:
            facets.refresh_conversation(
                source="analyst",
                thread_id=record.thread_id,
                conversation_start=record.conversation_start,
                conversation_end=record.conversation_end,
                total_tokens=record.total_tokens,
                total_cost=record.total_cost,
                expected_extracted_at=stored["extracted_at"],
            )
        return ProcessorResult(items_count=0, free=True), analysed_as, True
    result = processor.analyse(
        record, force=True, capture_memory=feeds_memory(session), brain_definitions=brain_definitions
    )
    return result, analysed_as, False


def feeds_memory(session: Mapping[str, Any]) -> bool:
    return session.get("owner_source") != _CLAIMED_BY_CLIENT


def _empty_stats() -> dict[str, Any]:
    return {**dict.fromkeys(_COUNTERS, 0), "last_skip_at": None, "errors_detail": []}


def run_store_sessions(
    processor: FacetsProcessor,
    *,
    max_sessions_per_run: int | None,
    deadline: float | None,
    now: datetime | None = None,
) -> dict[str, Any]:
    stats = _empty_stats()
    store = client_sessions_repo()
    ledger = session_processor_state_repo()
    candidates = store.analysis_candidates(
        (now or datetime.now(UTC)) - QUIET_PERIOD, ledger=LEDGER_NAME, version=processor.version
    )
    stats["scanned"] = len(candidates)
    users = users_repo()
    attempts = 0
    for index, session in enumerate(candidates):
        if max_sessions_per_run is not None and attempts >= max_sessions_per_run:
            stats["capped"] = len(candidates) - index
            break
        if deadline is not None and deadline - time.monotonic() < MIN_CALL_BUDGET_S:
            stats["capped"] = len(candidates) - index
            break
        key = session["legacy_key"]
        fingerprint = _fingerprint(session)
        if ledger.is_processed(LEDGER_NAME, key, fingerprint, version=processor.version, accept_newer=True):
            stats["skipped"] += 1
            continue
        owner = users.get_by_id(session["owner_user_id"])
        username = owner["email"] if owner else session["owner_user_id"]
        charged = not is_system_identity(owner)
        unchanged = False
        if not charged:
            result = ProcessorResult(items_count=0, free=True)
        else:
            attempts += 1
            token = TICK_DEADLINE.set(deadline)
            try:
                result, fingerprint, unchanged = _analyse_store(processor, session, store, fingerprint)
            except SessionNotSettled:
                attempts -= 1
                stats["skipped"] += 1
                continue
            except Exception as exc:
                logger.exception("facets: store session %s failed, leaving it for the next tick", session["id"])
                stats["errors"] += 1
                stats["errors_detail"].append({"session": key, "error": str(exc)})
                ledger.mark_processed(
                    processor_name=LEDGER_NAME,
                    session_file=key,
                    username=username,
                    items_count=0,
                    file_hash=f"{_FAILED_PREFIX}{fingerprint}",
                    version=processor.version,
                )
                continue
            finally:
                TICK_DEADLINE.reset(token)
        ledger.mark_processed(
            processor_name=LEDGER_NAME,
            session_file=key,
            username=username,
            items_count=result.items_count,
            file_hash=fingerprint,
            version=processor.version,
        )
        if unchanged:
            stats["skipped_unchanged"] += 1
            stats["last_skip_at"] = datetime.now(UTC).isoformat()
        if result.free:
            attempts -= int(charged)
            stats["skipped"] += 1
            continue
        stats["processed"] += 1
        stats["items_extracted"] += result.items_count
    return stats


def store_backlog(*, knowledge_signals: bool, now: datetime | None = None) -> dict[str, Any]:
    store = client_sessions_repo()
    settled = (now or datetime.now(UTC)) - QUIET_PERIOD
    version = facets_prompt_version(knowledge_signals=knowledge_signals)
    return store.analysis_backlog(settled, ledger=LEDGER_NAME, version=version)


def _shares(cap: int | None, budget: float | None) -> tuple[int | None, float | None]:
    store_cap = None if cap is None else (cap + 1) // 2
    store_budget = None if budget is None else budget / 2
    return store_cap, store_budget


def _analyst_workers() -> int:
    from app.instance_config import get_session_analysis_config
    from src.db_pg import get_engine

    cfg = get_session_analysis_config()
    if cfg is None or not use_pg():
        return 1
    configured = int(cfg["max_concurrent"])
    pool = get_engine().pool
    overflow = int(getattr(pool, "_max_overflow", 0) or 0)
    if overflow < 0:
        return max(1, configured)
    size = pool.size() if hasattr(pool, "size") else 0
    return max(1, min(configured, (size + overflow) // 3))


def run_facets_tick(
    conn: Any,
    processor: FacetsProcessor,
    *,
    max_sessions_per_run: int | None,
    time_budget_seconds: float | None = _DEFAULT_TIME_BUDGET_SECONDS,
    session_data_dir: Path | None = None,
) -> dict[str, Any]:
    started = time.monotonic()
    store_stats = _empty_stats()
    if use_pg():
        from app.worker.kinds_session_facets import note_correct_refusal_cutover

        note_correct_refusal_cutover()
        store_cap, store_budget = _shares(max_sessions_per_run, time_budget_seconds)
        deadline = None if store_budget is None else started + store_budget
        try:
            store_stats = run_store_sessions(processor, max_sessions_per_run=store_cap, deadline=deadline)
        except Exception as exc:
            logger.exception("facets: the session-store pass failed; analysing uploaded files only this tick")
            store_stats["errors"] += 1
            store_stats["errors_detail"].append({"session": "session-store", "error": str(exc)})
    used = store_stats["processed"] + store_stats["errors"]
    file_cap = None if max_sessions_per_run is None else max(max_sessions_per_run - used, 0)
    file_budget = None if time_budget_seconds is None else max(time_budget_seconds - (time.monotonic() - started), 0.0)
    workers = _analyst_workers() if conn is None else 1
    with ThreadPoolExecutor(max_workers=workers) as pool:
        file_stats = run_processor(
            conn,
            processor,
            session_data_dir=session_data_dir,
            max_sessions_per_run=file_cap,
            time_budget_seconds=file_budget,
            executor=pool,
            max_concurrent=workers,
        )
    combined = dict(file_stats)
    for counter in _COUNTERS:
        combined[counter] = file_stats.get(counter, 0) + store_stats[counter]
    combined["errors_detail"] = [*file_stats.get("errors_detail", []), *store_stats["errors_detail"]]
    combined["store"] = {
        **{counter: store_stats[counter] for counter in _COUNTERS},
        "last_skip_at": store_stats["last_skip_at"],
    }
    return combined
