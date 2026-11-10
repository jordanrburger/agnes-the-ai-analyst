from __future__ import annotations

import logging
import time
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from app.instance_config import get_session_sensitivity_config
from app.switches import switch_value
from services.session_pipeline.contract import TICK_DEADLINE, ProcessorResult
from services.session_pipeline.lib import compute_file_hash, parse_jsonl
from services.session_pipeline.runner import _DEFAULT_TIME_BUDGET_SECONDS, run_processor
from services.session_processors.facets import FacetsProcessor, MemoryCaptureIncomplete, record_from_turns
from services.session_processors.telemetry_merge import uploaded_file_path
from src.repositories import (
    client_sessions_repo,
    session_facets_repo,
    session_processor_state_repo,
    use_pg,
    users_repo,
)
from src.service_accounts import is_system_identity
from src.session_analysis.extract import rendered_prompt_hash
from src.session_analysis.record import ConversationRecord, facets_prompt_version
from src.session_telemetry.events import as_id
from src.session_telemetry.legacy_turns import legacy_turns

logger = logging.getLogger(__name__)

LEDGER_NAME = "facets-store"
QUIET_PERIOD = timedelta(minutes=30)
_FAILED_PREFIX = "failed:"
_UPLOAD_ONLY_PREFIX = "upload-only:"
_TEXT_MARK = "#t"
_COUNTERS = ("scanned", "processed", "skipped", "capped", "errors", "items_extracted")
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
) -> tuple[ProcessorResult, str]:
    record = record_from_store(session, store.events(session["id"]))
    text = rendered_prompt_hash(
        record,
        knowledge_signals=processor.knowledge_signals,
        model=processor.model,
        owner_source=session.get("owner_source"),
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
        return ProcessorResult(items_count=0, free=True), analysed_as
    return processor.analyse(record, force=True, capture_memory=feeds_memory(session)), analysed_as


def _readable_upload(session: Mapping[str, Any], store: Any) -> Path | None:
    if not session["has_file"]:
        return None
    if store.private_session_of(session["owner_user_id"], [session["client_session_id"]]):
        return None
    return uploaded_file_path(session["legacy_key"])


def _store_holds_more(
    rows: Sequence[Mapping[str, Any]], record: ConversationRecord, turns: Sequence[Mapping[str, Any]]
) -> bool:
    roles = {"prompt": "user", "response": "assistant"}
    said = Counter((message.role, message.content) for message in record.messages)
    linked_prompts = {f"p:{prompt_id}" for turn in turns if (prompt_id := as_id(turn.get("promptId")))}
    telemetry: Counter[tuple[str, str]] = Counter()
    for row in rows:
        role = roles.get(row["kind"])
        if role is None or row["agent"] or not row["content"]:
            continue
        if row["source"] == "telemetry":
            telemetry[(role, row["content"])] += 1
        elif row["kind"] == "response" or row["event_key"] in linked_prompts:
            said[(role, row["content"])] -= 1
    return any(count > said[message] for message, count in telemetry.items())


def feeds_memory(session: Mapping[str, Any]) -> bool:
    return session.get("owner_source") != _CLAIMED_BY_CLIENT


def _analyse_upload(
    processor: FacetsProcessor, session: Mapping[str, Any], path: Path, store: Any, ledger: Any, username: str
) -> tuple[ProcessorResult, str]:
    key = session["legacy_key"]
    file_hash = compute_file_hash(path)
    turns = parse_jsonl(path)
    record = record_from_turns(turns, thread_id=session["client_session_id"], user_id=session["owner_user_id"])
    fingerprint = _fingerprint(session)
    if _store_holds_more(store.events(session["id"]), record, turns):
        fingerprint = f"{_UPLOAD_ONLY_PREFIX}{fingerprint}"
    stored = session_facets_repo().get_cache_key("analyst", record.thread_id)
    if stored and stored[0] and record.conversation_end and stored[0] > record.conversation_end:
        return ProcessorResult(items_count=0, free=True), fingerprint
    analysed = (
        ledger.is_processed(processor.name, key, file_hash, version=processor.version, accept_newer=True)
        and ledger.get_states_for_session_files(processor.name, [key])[key]["items_extracted"] > 0
    )

    def record_file_read(items_count: int) -> None:
        ledger.mark_processed(
            processor_name=processor.name,
            session_file=key,
            username=username,
            items_count=items_count,
            file_hash=file_hash,
            version=processor.version,
        )

    capture_memory = feeds_memory(session)
    try:
        result = processor.analyse(
            record,
            force=not analysed,
            arrived_at=datetime.fromtimestamp(path.stat().st_mtime, UTC),
            capture_memory=capture_memory,
        )
    except MemoryCaptureIncomplete:
        record_file_read(1)
        raise
    if result.items_count and capture_memory:
        record_file_read(result.items_count)
    return result, fingerprint


def _empty_stats() -> dict[str, Any]:
    return {**dict.fromkeys(_COUNTERS, 0), "errors_detail": []}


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
        upload = None
        if not switch_value("session_analysis_telemetry_sessions"):
            upload = _readable_upload(session, store)
            if upload is None:
                stats["skipped"] += 1
                continue
        if max_sessions_per_run is not None and attempts >= max_sessions_per_run:
            stats["capped"] = len(candidates) - index
            break
        if deadline is not None and time.monotonic() > deadline:
            stats["capped"] = len(candidates) - index
            break
        key = session["legacy_key"]
        fingerprint = _fingerprint(session)
        processed_as = [fingerprint] if upload is None else [fingerprint, f"{_UPLOAD_ONLY_PREFIX}{fingerprint}"]
        if any(
            ledger.is_processed(LEDGER_NAME, key, done, version=processor.version, accept_newer=True)
            for done in processed_as
        ):
            stats["skipped"] += 1
            continue
        owner = users.get_by_id(session["owner_user_id"])
        username = owner["email"] if owner else session["owner_user_id"]
        charged = not is_system_identity(owner)
        if not charged:
            result = ProcessorResult(items_count=0, free=True)
        else:
            attempts += 1
            token = TICK_DEADLINE.set(deadline)
            try:
                if upload is None:
                    result, fingerprint = _analyse_store(processor, session, store, fingerprint)
                else:
                    result, fingerprint = _analyse_upload(processor, session, upload, store, ledger, username)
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
    version = facets_prompt_version(
        knowledge_signals=knowledge_signals, sensitivity=get_session_sensitivity_config() is not None
    )
    if switch_value("session_analysis_telemetry_sessions"):
        return store.analysis_backlog(settled, ledger=LEDGER_NAME, version=version)
    waiting = [
        session
        for session in store.analysis_backlog_files(settled, ledger=LEDGER_NAME, version=version)
        if uploaded_file_path(session["legacy_key"]) is not None
    ]
    return {"count": len(waiting), "oldest": min((s["last_received_at"] for s in waiting), default=None)}


def _shares(cap: int | None, budget: float | None) -> tuple[int | None, float | None]:
    store_cap = None if cap is None else (cap + 1) // 2
    store_budget = None if budget is None else budget / 2
    return store_cap, store_budget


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
    file_stats = run_processor(
        conn,
        processor,
        session_data_dir=session_data_dir,
        max_sessions_per_run=file_cap,
        time_budget_seconds=file_budget,
    )
    combined = dict(file_stats)
    for counter in _COUNTERS:
        combined[counter] = file_stats.get(counter, 0) + store_stats[counter]
    combined["errors_detail"] = [*file_stats.get("errors_detail", []), *store_stats["errors_detail"]]
    combined["store"] = {counter: store_stats[counter] for counter in _COUNTERS}
    return combined
