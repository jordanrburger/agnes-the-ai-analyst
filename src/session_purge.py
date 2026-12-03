from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field, fields
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from src.repository_errors import RequiresPostgresBackend

PERMANENT_DELETE_KILL_REASON = "user_delete"

logger = logging.getLogger(__name__)

CHAT_TRANSCRIPT_PREFIX = "chat-"
TRANSCRIPT_SUFFIX = ".jsonl"
WATERMARK_SUFFIX = ".watermark"
ANALYST_SOURCE = "analyst"
CHAT_SOURCE = "chat"
_SESSION_ID_PEEK_LINES = 50
_BATCH_SIZE = 500
_ROLLOUT_PREFIX = "rollout-"
ORPHAN_SWEEP_PAGE = 500
ORPHAN_SWEEP_PAGES = 20


@dataclass
class PurgeReport:
    transcript_files: int = 0
    usage_events: int = 0
    usage_turns: int = 0
    processor_state: int = 0
    annotations: int = 0
    facets: int = 0
    memory_signals: int = 0
    memory_notes: int = 0
    memory_usage: int = 0
    decision_usage: int = 0
    schedule_proposals: int = 0
    agent_schedules: int = 0
    proposal_evidence: int = 0
    agent_runs: int = 0
    llm_usage: int = 0
    llm_calls: int = 0
    cap_refusals: int = 0
    agent_scope_snapshots: int = 0
    agent_run_shadows: int = 0
    card_frames: int = 0
    client_sessions: int = 0
    knowledge_repositories: int = 0
    data_request_reports: int = 0
    fast_path_decisions: int = 0
    brain_score_answers: int = 0
    failed: list[str] = field(default_factory=list)
    skipped_shared_dirs: list[str] = field(default_factory=list)

    def add(self, other: PurgeReport) -> PurgeReport:
        for spec in fields(self):
            mine = getattr(self, spec.name)
            theirs = getattr(other, spec.name)
            if isinstance(mine, list):
                mine.extend(item for item in theirs if item not in mine)
            else:
                setattr(self, spec.name, mine + theirs)
        return self

    def as_params(self) -> dict[str, Any]:
        return {spec.name: getattr(self, spec.name) for spec in fields(self)}


def session_roots() -> list[Path]:
    from src.db import _get_data_dir

    candidates = [
        Path(os.environ.get("SESSION_DATA_DIR", "/data/user_sessions")),
        _get_data_dir() / "user_sessions",
    ]
    return list(dict.fromkeys(candidate.resolve() for candidate in candidates))


def chat_transcript_name(chat_id: str) -> str:
    return f"{CHAT_TRANSCRIPT_PREFIX}{chat_id}{TRANSCRIPT_SUFFIX}"


def transcript_expired(last_activity: datetime | None, retention_days: int, *, now: datetime | None = None) -> bool:
    if retention_days <= 0 or last_activity is None:
        return False
    aware = last_activity if last_activity.tzinfo is not None else last_activity.replace(tzinfo=UTC)
    return aware < (now or datetime.now(UTC)) - timedelta(days=retention_days)


def purge_session_files(
    session_files: Sequence[str], *, keep_files_on_failure: bool = False, thread_ids_from_content: bool = True
) -> PurgeReport:
    report = PurgeReport()
    keys = list(dict.fromkeys(key for key in session_files if key))
    for start in range(0, len(keys), _BATCH_SIZE):
        batch = keys[start : start + _BATCH_SIZE]
        report.add(_purge_batch(batch, keep_files_on_failure, thread_ids_from_content))
    return report


def purge_chat_sessions(chat_ids: Sequence[str], owner_user_id: str | None = None) -> PurgeReport:
    report = PurgeReport()
    ids = list(dict.fromkeys(chat_id for chat_id in chat_ids if _is_single_path_component(chat_id)))
    if not ids:
        return report

    from src.repositories import (
        agent_run_shadows_repo,
        agent_runs_repo,
        agent_schedule_proposals_repo,
        agent_schedules_repo,
        agents_repo,
        brain_score_repo,
        chat_card_facts_repo,
        company_decision_usage_repo,
        improvement_proposals_repo,
        llm_usage_repo,
        memory_item_usage_repo,
        memory_signals_repo,
        session_facets_repo,
        usage_turns_repo,
    )

    if owner_user_id and _is_single_path_component(owner_user_id):
        exports = [f"{owner_user_id}/{chat_transcript_name(chat_id)}" for chat_id in ids]
        report.add(purge_session_files(exports, thread_ids_from_content=False))
    report.usage_turns += _attempt(
        report,
        "usage_turns",
        lambda: usage_turns_repo().delete_for_session_files([chat_transcript_name(chat_id) for chat_id in ids]),
    )
    thread_keys = [(source, chat_id) for chat_id in ids for source in (CHAT_SOURCE, ANALYST_SOURCE)]
    report.facets += _attempt(report, "session_facets", lambda: session_facets_repo().delete_threads(thread_keys))
    report.memory_signals += _attempt(
        report, "memory_signals", lambda: memory_signals_repo().delete_threads(thread_keys)
    )
    report.fast_path_decisions += _attempt(report, "fast_path_decisions", lambda: _delete_fast_path(thread_keys))
    report.memory_usage += _attempt(
        report, "memory_item_usage", lambda: memory_item_usage_repo().delete_threads(thread_keys)
    )
    report.decision_usage += _attempt(
        report, "company_decision_usage", lambda: company_decision_usage_repo().delete_threads(thread_keys)
    )
    report.schedule_proposals += _attempt(
        report, "agent_schedule_proposals", lambda: agent_schedule_proposals_repo().purge_for_sessions(ids)
    )
    report.proposal_evidence += _attempt(
        report,
        "improvement_proposal_evidence",
        lambda: improvement_proposals_repo().delete_evidence_for_threads(thread_keys),
    )
    report.data_request_reports += _delete_found_reports(report, thread_keys)
    report.agent_runs += _attempt(report, "agent_runs", lambda: agent_runs_repo().scrub_sessions(ids))
    report.agent_schedules += _attempt(
        report, "agent_schedules", lambda: agent_schedules_repo().clear_home_sessions(ids)
    )
    report.llm_usage += _attempt(report, "llm_usage", lambda: llm_usage_repo().scrub_sessions(ids))
    report.agent_scope_snapshots += _attempt(
        report, "agent_scope_snapshots", lambda: agents_repo().scrub_scope_snapshot_sessions(ids)
    )
    report.agent_run_shadows += _attempt(
        report, "agent_run_shadows", lambda: agent_run_shadows_repo().delete_for_sessions(ids)
    )
    report.card_frames += _attempt(report, "chat_card_facts", lambda: chat_card_facts_repo().scrub_sessions(ids))
    report.brain_score_answers += _attempt(
        report, "brain_score_attempts", lambda: brain_score_repo().scrub_sessions(ids)
    )
    return report


def purge_user(user_id: str, user_email: str, chat_ids: Sequence[str]) -> PurgeReport:
    from src.repositories import (
        agent_runs_repo,
        agent_schedule_proposals_repo,
        agents_repo,
        client_sessions_repo,
        chat_cap_refusals_repo,
        company_decision_usage_repo,
        llm_calls_repo,
        llm_usage_repo,
        memory_notes_repo,
        memory_signals_repo,
        usage_repo,
        usage_turns_repo,
    )

    erased_lessons = PurgeReport()
    erased_lessons.memory_signals += _attempt(
        erased_lessons, "memory_signals", lambda: _erase_agent_lessons_from(user_id)
    )
    report = purge_chat_sessions(chat_ids, owner_user_id=user_id)
    report.add(erased_lessons)
    dir_names = _listing(report, "transcript_files", lambda: _dir_names_owned_by(report, user_id, user_email))

    on_disk = _listing(report, "transcript_files", lambda: _transcripts_in(dir_names))
    recorded = _listing(
        report,
        "usage_session_summary",
        lambda: [key for key, _ in usage_repo().session_keys_for_user(user_id, dir_names)],
    )
    report.add(purge_session_files([key for key in (*on_disk, *recorded) if _dir_of(key) in dir_names]))
    report.transcript_files += _attempt(report, "transcript_files", lambda: _remove_dirs(dir_names))

    report.usage_events += _attempt(report, "usage_events", lambda: usage_repo().purge_for_user(user_id))
    _drop_activity_cache([user_id])
    report.usage_turns += _attempt(report, "usage_turns", lambda: usage_turns_repo().delete_for_user(user_id))
    report.agent_runs += _attempt(report, "agent_runs", lambda: agent_runs_repo().purge_user(user_id))
    report.llm_usage += _attempt(report, "llm_usage", lambda: llm_usage_repo().scrub_user_identity(user_id))
    report.llm_calls += _attempt(report, "llm_calls", lambda: llm_calls_repo().scrub_user_identity(user_id))
    report.cap_refusals += _attempt(report, "cap_refusals", lambda: chat_cap_refusals_repo().delete_for_user(user_id))
    report.agent_scope_snapshots += _attempt(
        report, "agent_scope_snapshots", lambda: agents_repo().scrub_scope_snapshot_caller(user_id)
    )
    released: list[str] = []
    report.client_sessions += _attempt(
        report, "client_sessions", lambda: client_sessions_repo().purge_owner(user_id, user_email, removed=released)
    )
    report.add(purge_released_session_analysis(released))
    report.memory_signals += _attempt(
        report, "memory_signals", lambda: memory_signals_repo().delete_personal_for_owner(user_id)
    )
    report.memory_signals += _attempt(report, "memory_signals", lambda: _erase_promotions_of(user_id))
    report.fast_path_decisions += _attempt(
        report, "fast_path_decisions", lambda: _fast_path_repo().delete_for_user(user_id)
    )
    report.memory_notes += _attempt(
        report, "memory_items", lambda: memory_notes_repo().erase_user(user_id, forget_setting=True)["notes"]
    )
    report.decision_usage += _attempt(
        report, "company_decision_usage", lambda: company_decision_usage_repo().delete_for_user(user_id)
    )
    report.schedule_proposals += _attempt(
        report, "agent_schedule_proposals", lambda: agent_schedule_proposals_repo().purge_for_user(user_id)
    )
    report.knowledge_repositories += _attempt(
        report, "knowledge_repositories", lambda: int(_erase_knowledge_repository(user_id))
    )
    return report


def _fast_path_repo():
    from src.repositories import fast_path_decisions_repo

    return fast_path_decisions_repo()


def _delete_fast_path(keys: Sequence[tuple[str, str]]) -> int:
    return _fast_path_repo().delete_threads(keys)


def _erase_promotions_of(user_id: str) -> int:
    from src.corporate_memory.promotion import erase_promotions_of

    return erase_promotions_of(user_id)


def _erase_knowledge_repository(user_id: str) -> bool:
    from src.knowledge_repository.service import erase_knowledge_repository

    return bool(erase_knowledge_repository(user_id)["erased"])


def _erase_agent_lessons_from(user_id: str) -> int:
    from src.corporate_memory.agent_capture import erase_agent_lessons_from

    return erase_agent_lessons_from(user_id)


def purge_session_analysis(thread_ids: Sequence[str], source: str = ANALYST_SOURCE) -> PurgeReport:
    from src.repositories import (
        improvement_proposals_repo,
        memory_signals_repo,
        session_facets_repo,
    )

    report = PurgeReport()
    keys = [(source, thread_id) for thread_id in dict.fromkeys(thread_ids) if thread_id]
    if not keys:
        return report
    report.facets += _attempt(report, "session_facets", lambda: session_facets_repo().delete_threads(keys))
    report.memory_signals += _attempt(report, "memory_signals", lambda: memory_signals_repo().delete_threads(keys))
    report.fast_path_decisions += _attempt(report, "fast_path_decisions", lambda: _delete_fast_path(keys))
    report.proposal_evidence += _attempt(
        report,
        "improvement_proposal_evidence",
        lambda: improvement_proposals_repo().delete_evidence_for_threads(keys),
    )
    report.data_request_reports += _delete_found_reports(report, keys)
    return report


def withdraw_held_signals(thread_ids: Sequence[str], source: str = ANALYST_SOURCE) -> PurgeReport:
    from src.repositories import improvement_proposals_repo, memory_signals_repo

    report = PurgeReport()
    keys = [(source, thread_id) for thread_id in dict.fromkeys(thread_ids) if thread_id]
    if not keys:
        return report
    report.memory_signals += _attempt(report, "memory_signals", lambda: memory_signals_repo().delete_threads(keys))
    report.fast_path_decisions += _attempt(report, "fast_path_decisions", lambda: _delete_fast_path(keys))
    report.proposal_evidence += _attempt(
        report,
        "improvement_proposal_evidence",
        lambda: improvement_proposals_repo().delete_evidence_for_threads(keys),
    )
    report.data_request_reports += _delete_found_reports(report, keys)
    return report


def _delete_found_reports(report: PurgeReport, keys: Sequence[tuple[str, str]]) -> int:
    from src.repositories import cant_answer_reports_repo

    deleted = _attempt(report, "cant_answer_reports", lambda: cant_answer_reports_repo().delete_found_for_threads(keys))
    if deleted:
        try:
            from app.services.admin_queue_notify import refresh_waiting_counts

            refresh_waiting_counts()
        except Exception:
            logger.warning("session purge: the admin queue could not be refreshed", exc_info=True)
    return deleted


def purge_transcript_files(session_files: Sequence[str]) -> PurgeReport:
    report = PurgeReport()
    for key in dict.fromkeys(key for key in session_files if key):
        report.transcript_files += _attempt(report, "transcript_files", lambda key=key: _unlink_transcript(key))
    return report


def purge_released_session_analysis(client_session_ids: Sequence[str]) -> PurgeReport:
    report = PurgeReport()
    ids = [thread_id for thread_id in dict.fromkeys(client_session_ids) if thread_id]
    if not ids:
        return report
    held = _sources_remaining(report, ids)
    if held is None:
        return report
    return report.add(purge_session_analysis([thread_id for thread_id in ids if thread_id not in held]))


def purge_orphaned_session_analysis(
    older_than: datetime, *, page: int = ORPHAN_SWEEP_PAGE, pages: int = ORPHAN_SWEEP_PAGES
) -> PurgeReport:
    from src.repositories import session_facets_repo

    report = PurgeReport()
    try:
        repo = session_facets_repo()
    except RequiresPostgresBackend:
        return report
    held: set[str] | None = None
    after = ""
    for _ in range(pages):
        orphans = _listing(
            report,
            "session_facets",
            lambda after=after: repo.orphaned_analyst_threads(before=older_than, limit=page, after=after),
        )
        if not orphans:
            break
        if held is None:
            held = _visible_disk_ids(report)
            if held is None:
                break
        report.add(purge_session_analysis([thread_id for thread_id in orphans if thread_id not in held]))
        if len(orphans) < page or report.failed:
            break
        after = orphans[-1]
    return report


def _sources_remaining(report: PurgeReport, thread_ids: list[str]) -> set[str] | None:
    from src.repositories import client_sessions_repo, usage_repo

    on_disk = _visible_disk_ids(report)
    if on_disk is None:
        return None
    try:
        stored = set(client_sessions_repo().owners_by_client_session_id(thread_ids))
        summarised = usage_repo().session_ids_claimed_by_other_files(thread_ids, [])
    except Exception:
        logger.exception("session purge: could not tell which session ids another transcript still holds")
        report.failed.append("session_facets")
        return None
    return stored | summarised | on_disk


def _visible_disk_ids(report: PurgeReport) -> set[str] | None:
    from src.repositories import session_facets_repo

    try:
        expected = session_facets_repo().transcript_files_recorded()
    except Exception:
        logger.exception("session purge: could not tell whether uploaded transcripts are recorded")
        expected = True
    unreadable = [root for root in _configured_roots() if not _readable(root)] if expected else []
    found = [] if unreadable else _listing(report, "transcript_files", lambda: list(_ids_on_disk()))
    if report.failed:
        return None
    if expected and (unreadable or not found):
        logger.warning(
            "session purge: uploaded transcripts are recorded but %s holds none this process can read; "
            "deleting no analysis",
            ", ".join(str(root) for root in unreadable or session_roots()),
        )
        report.failed.append("transcript_files")
        return None
    return set(found)


def _configured_roots() -> list[Path]:
    from src.db import _get_data_dir

    roots = [_get_data_dir() / "user_sessions"]
    if os.environ.get("SESSION_DATA_DIR"):
        roots.append(Path(os.environ["SESSION_DATA_DIR"]))
    return list(dict.fromkeys(root.resolve() for root in roots))


def _readable(root: Path) -> bool:
    try:
        with os.scandir(root):
            return True
    except OSError:
        return False


def _ids_on_disk() -> set[str]:
    ids: set[str] = set()
    for root in session_roots():
        for path in _transcripts_under(root):
            stem = path.name[: -len(TRANSCRIPT_SUFFIX)]
            ids.update((_key(path), stem))
            if stem.startswith(_ROLLOUT_PREFIX):
                ids.update(stem[i + 1 :] for i, c in enumerate(stem) if c == "-")
            peeked = _peeked_session_id(path)
            if peeked:
                ids.add(peeked)
    return ids


def purge_expired_transcripts(retention_days: int, *, now: datetime | None = None) -> PurgeReport:
    if retention_days <= 0:
        return PurgeReport()
    cutoff = ((now or datetime.now(UTC)) - timedelta(days=retention_days)).timestamp()
    report = PurgeReport()
    expired = _listing(report, "transcript_files", lambda: _expired_keys(cutoff))
    report.brain_score_answers += _attempt(report, "brain_score_attempts", lambda: _scrub_scoring(expired))
    return report.add(purge_session_files(expired, keep_files_on_failure=True))


def _scrub_scoring(keys: list[str]) -> int:
    from src.repositories import brain_score_repo

    return brain_score_repo().scrub_sessions([chat_id for key in keys if (chat_id := _owned_chat_id(key))])


def _owned_chat_id(key: str) -> str | None:
    from src.repositories import chat_session_repo, users_repo

    parts = _split_key(key)
    if parts is None:
        return None
    owner_dir, name = parts
    if not (name.startswith(CHAT_TRANSCRIPT_PREFIX) and name.endswith(TRANSCRIPT_SUFFIX)):
        return None
    chat_id = name[len(CHAT_TRANSCRIPT_PREFIX) : -len(TRANSCRIPT_SUFFIX)]
    session = chat_session_repo().get_session(chat_id)
    owner = users_repo().get_by_id(owner_dir)
    if session is None or owner is None or not owner.get("email"):
        return None
    return chat_id if str(owner["email"]).lower() == str(session.user_email).lower() else None


def _purge_batch(keys: list[str], keep_files_on_failure: bool, thread_ids_from_content: bool) -> PurgeReport:
    from src.repositories import (
        company_decision_usage_repo,
        improvement_proposals_repo,
        memory_item_usage_repo,
        memory_signals_repo,
        session_annotations_repo,
        session_facets_repo,
        session_processor_state_repo,
        usage_repo,
        usage_turns_repo,
    )

    report = PurgeReport()
    thread_ids = _unshared_thread_ids(report, keys) if thread_ids_from_content else keys
    facet_keys = [(ANALYST_SOURCE, thread_id) for thread_id in thread_ids]
    report.facets += _attempt(report, "session_facets", lambda: session_facets_repo().delete_threads(facet_keys))
    report.memory_signals += _attempt(
        report, "memory_signals", lambda: memory_signals_repo().delete_threads(facet_keys)
    )
    report.fast_path_decisions += _attempt(report, "fast_path_decisions", lambda: _delete_fast_path(facet_keys))
    owners = _owner_user_ids(keys)
    report.memory_usage += _attempt(
        report, "memory_item_usage", lambda: memory_item_usage_repo().delete_threads(facet_keys, user_ids=owners)
    )
    report.decision_usage += _attempt(
        report,
        "company_decision_usage",
        lambda: company_decision_usage_repo().delete_threads(facet_keys, user_ids=owners),
    )
    report.proposal_evidence += _attempt(
        report,
        "improvement_proposal_evidence",
        lambda: improvement_proposals_repo().delete_evidence_for_threads(facet_keys),
    )
    report.data_request_reports += _delete_found_reports(report, facet_keys)
    report.usage_turns += _attempt(report, "usage_turns", lambda: usage_turns_repo().delete_for_session_files(keys))
    report.processor_state += _attempt(
        report, "session_processor_state", lambda: session_processor_state_repo().delete_for_session_files(keys)
    )
    report.annotations += _attempt(
        report, "session_annotations", lambda: sum(1 for key in keys if session_annotations_repo().delete(key))
    )
    for key in keys:
        report.usage_events += _attempt(report, "usage_events", lambda key=key: usage_repo().purge_for_session(key))
    _drop_activity_cache(owners)
    survivors: list[str] = []
    report.client_sessions += _attempt(report, "client_sessions", lambda: _retract_from_store(keys, survivors))
    for session_id in survivors:
        _reproject(session_id)
    if keep_files_on_failure and report.failed:
        return report
    for key in keys:
        report.transcript_files += _attempt(report, "transcript_files", lambda key=key: _unlink_transcript(key))
    return report


def _drop_activity_cache(user_ids: Iterable[str]) -> None:
    from app.services.activity_summary import drop_user_activity_cache

    for user_id in user_ids:
        drop_user_activity_cache(user_id)


def _retract_from_store(keys: list[str], survivors: list[str]) -> int:
    from src.repositories import client_sessions_repo

    retracted, kept = client_sessions_repo().retract_files(keys)
    survivors.extend(kept)
    return retracted


def _reproject(session_id: str) -> None:
    try:
        from src.session_telemetry.projection import project_session

        project_session(session_id)
    except Exception:
        logger.warning("session purge: re-projection of %s failed, queueing it", session_id, exc_info=True)
        try:
            from app.worker.kinds_client_session_projection import enqueue_projection

            enqueue_projection(session_id)
        except Exception:
            logger.error("session purge: could not queue the projection of %s", session_id, exc_info=True)


def _unshared_thread_ids(report: PurgeReport, keys: list[str]) -> list[str]:
    from src.repositories import usage_repo

    own = list(keys)
    derived = list(dict.fromkeys(thread_id for key in keys for thread_id in _content_thread_ids(key)))
    if not derived:
        return own
    try:
        claimed = usage_repo().session_ids_claimed_by_other_files(derived, keys)
        held = _held_by_other_owners(derived, _owner_user_ids(keys))
    except Exception:
        logger.exception("session purge: could not tell which session ids other transcripts still use")
        report.failed.append("session_facets")
        return own
    spared = claimed | held
    return list(dict.fromkeys([*own, *(thread_id for thread_id in derived if thread_id not in spared)]))


def _held_by_other_owners(thread_ids: list[str], owners: list[str]) -> set[str]:
    from src.repositories import client_sessions_repo

    try:
        stored = client_sessions_repo().owners_by_client_session_id(thread_ids)
    except RequiresPostgresBackend:
        return set()
    allowed = set(owners)
    return {thread_id for thread_id, users in stored.items() if not users <= allowed}


def _content_thread_ids(session_file: str) -> list[str]:
    from src.repositories import usage_repo

    thread_ids = []
    try:
        summary = usage_repo().get_session_summary(session_file)
    except Exception:
        logger.warning("session purge: no usage summary readable for %s", session_file, exc_info=True)
        summary = None
    if summary and summary.get("session_id"):
        thread_ids.append(str(summary["session_id"]))
    peeked = _peek_session_id(session_file)
    if peeked:
        thread_ids.append(peeked)
    return [thread_id for thread_id in dict.fromkeys(thread_ids) if thread_id != session_file]


def _expired_keys(cutoff: float) -> list[str]:
    every_copy_expired: dict[str, bool] = {}
    for root in session_roots():
        for path in _transcripts_under(root):
            key = _key(path)
            every_copy_expired[key] = every_copy_expired.get(key, True) and _is_expired(path, cutoff)
    return [key for key, expired in every_copy_expired.items() if expired]


def _is_expired(path: Path, cutoff: float) -> bool:
    modified = _modified_at(path)
    if modified is None:
        return False
    if modified < cutoff:
        return True
    if not path.name.startswith(CHAT_TRANSCRIPT_PREFIX):
        return False
    last_message = _vouched_last_message_at(path)
    return last_message is not None and last_message < cutoff


def _vouched_last_message_at(transcript: Path) -> float | None:
    try:
        sidecar = transcript.with_name(transcript.name + WATERMARK_SUFFIX).read_bytes()
        payload = json.loads(sidecar.decode("utf-8", errors="replace"))
        if not isinstance(payload, dict) or not isinstance(payload.get("last_message_at"), str):
            return None
        if payload.get("content_sha256") != hashlib.sha256(transcript.read_bytes()).hexdigest():
            return None
        parsed = datetime.fromisoformat(payload["last_message_at"])
    except (OSError, ValueError):
        return None
    return (parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)).timestamp()


def _modified_at(path: Path) -> float | None:
    try:
        return path.stat().st_mtime
    except OSError:
        return None


def _attempt(report: PurgeReport, store: str, action: Callable[[], int]) -> int:
    try:
        return int(action() or 0)
    except RequiresPostgresBackend:
        return 0
    except Exception:
        logger.exception("session purge: %s could not be purged", store)
        if store not in report.failed:
            report.failed.append(store)
        return 0


def _listing(report: PurgeReport, store: str, action: Callable[[], list[Any]]) -> list[Any]:
    try:
        return action()
    except Exception:
        logger.exception("session purge: %s could not be listed", store)
        if store not in report.failed:
            report.failed.append(store)
        return []


def _is_single_path_component(name: str) -> bool:
    return bool(name) and name not in {".", ".."} and "/" not in name and "\\" not in name and "\x00" not in name


def _split_key(session_file: str) -> tuple[str, str] | None:
    parts = session_file.split("/")
    if len(parts) != 2 or not all(_is_single_path_component(part) for part in parts):
        return None
    return parts[0], parts[1]


def _key(path: Path) -> str:
    return f"{path.parent.name}/{path.name}"


def _owner_user_ids(keys: list[str]) -> list[str]:
    from services.session_pipeline.runner import resolve_user_identity

    owners: set[str] = set()
    for directory in {d for d in (_dir_of(key) for key in keys) if d}:
        owners.add(directory)
        try:
            user_id, _email = resolve_user_identity(directory)
        except Exception:
            logger.warning("session purge: could not resolve the owner of %s", directory, exc_info=True)
            continue
        if user_id:
            owners.add(user_id)
    return sorted(owners)


def _dir_of(session_file: str) -> str | None:
    parts = _split_key(session_file)
    return parts[0] if parts else None


def _contained(root: Path, *parts: str) -> Path | None:
    candidate = root.joinpath(*parts).resolve()
    return candidate if root in candidate.parents else None


def _transcript_paths(session_file: str) -> list[Path]:
    parts = _split_key(session_file)
    if parts is None:
        return []
    paths = [_contained(root, *parts) for root in session_roots()]
    return [path for path in paths if path is not None]


def _unlink_transcript(session_file: str) -> int:
    removed = 0
    for transcript in _transcript_paths(session_file):
        for path in (transcript, transcript.with_name(transcript.name + WATERMARK_SUFFIX)):
            if path.is_file():
                path.unlink()
                removed += 1
    return removed


def _peek_session_id(session_file: str) -> str | None:
    for transcript in _transcript_paths(session_file):
        session_id = _peeked_session_id(transcript)
        if session_id:
            return session_id
    return None


def _peeked_session_id(transcript: Path) -> str | None:
    try:
        with transcript.open(encoding="utf-8", errors="replace") as handle:
            for _, line in zip(range(_SESSION_ID_PEEK_LINES), handle):
                session_id = _session_id_of(line)
                if session_id:
                    return session_id
    except OSError:
        return None
    return None


def _session_id_of(line: str) -> str | None:
    try:
        turn = json.loads(line)
    except ValueError:
        return None
    session_id = turn.get("sessionId") if isinstance(turn, dict) else None
    return str(session_id) if session_id else None


def _transcripts_under(root: Path) -> Iterator[Path]:
    if not root.is_dir():
        return
    for directory in root.iterdir():
        if directory.is_dir():
            yield from (path for path in directory.glob(f"*{TRANSCRIPT_SUFFIX}") if path.is_file())


def _transcripts_in(dir_names: Iterable[str]) -> list[str]:
    keys = []
    for root in session_roots():
        for name in dir_names:
            directory = _contained(root, name)
            if directory is not None and directory.is_dir():
                keys.extend(_key(path) for path in directory.glob(f"*{TRANSCRIPT_SUFFIX}") if path.is_file())
    return list(dict.fromkeys(keys))


def _remove_dirs(dir_names: Iterable[str]) -> int:
    removed = 0
    for root in session_roots():
        for name in dir_names:
            directory = _contained(root, name)
            if directory is None or not directory.is_dir():
                continue
            removed += sum(1 for path in directory.rglob("*") if path.is_file())
            shutil.rmtree(directory)
    return removed


def _dir_names_owned_by(report: PurgeReport, user_id: str, user_email: str) -> list[str]:
    names = [user_id] if _is_single_path_component(user_id) else []
    legacy = user_email.split("@")[0] if "@" in user_email else ""
    if not _is_single_path_component(legacy) or legacy == user_id:
        return names
    if not _resolves_to_an_account(legacy):
        return [*names, legacy]
    if any((root / legacy).is_dir() for root in session_roots()):
        report.skipped_shared_dirs.append(legacy)
    return names


def _resolves_to_an_account(dir_name: str) -> bool:
    from src.repositories import users_repo

    try:
        repo = users_repo()
        return bool(repo.get_by_id(dir_name) or repo.get_by_email_prefix(dir_name))
    except Exception:
        logger.warning("session purge: could not resolve who owns %s; leaving it", dir_name, exc_info=True)
        return True
