from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from src.repository_errors import RequiresPostgresBackend
from src.session_sensitivity.policy import (
    NORMAL,
    RULE_CATEGORIES,
    DecisionChange,
    SensitivityConfig,
    actions_digest,
    category_entry,
    decide,
    erase_delay,
    missing_required,
    never_looser,
    stored_categories,
)

logger = logging.getLogger(__name__)

PURGE_PAGE = 200
ANALYST_SOURCE = "analyst"
CHAT_SOURCE = "chat"
BUILTIN = "builtin"
ERASED = "[removed: session analysis erased this conversation's content]"


def retention_days() -> int:
    from app.instance_config import get_session_sensitivity_config, get_session_sensitivity_hold_days
    from src.repositories import session_classification_repo

    days = get_session_sensitivity_hold_days()
    if get_session_sensitivity_config() is not None:
        return days
    try:
        return days if session_classification_repo().has_pending_not_saved() else 0
    except RequiresPostgresBackend:
        return 0


def _running(last_event_at: datetime | None, quiet_minutes: int, now: datetime) -> bool:
    return last_event_at is not None and last_event_at > now - timedelta(minutes=quiet_minutes)


def redecide_stored(*, now: datetime | None = None) -> dict[str, int]:
    from app.instance_config import get_session_sensitivity_config
    from src.repositories import session_classification_repo
    from src.session_sensitivity.builtin import thresholds_digest

    result = {"checked": 0, "changed": 0}
    config = get_session_sensitivity_config()
    if config is None:
        return result
    try:
        repo = session_classification_repo()
    except RequiresPostgresBackend:
        return result
    now = now or datetime.now(UTC)
    digest = thresholds_digest(config.builtin_categories)
    erase_after = erase_delay(config)
    held: list[tuple[str, str]] = []
    after = None
    while True:
        rows = repo.scored_page(PURGE_PAGE, after)
        for row in rows:
            result["checked"] += 1
            if (row["versions"] or {}).get("thresholds") == digest:
                continue
            chunks = repo.chunk_details(row["source"], row["thread_id"])
            written = repo.update_decision(
                row["source"],
                row["thread_id"],
                _thresholds_redecide(config, digest, row, chunks, now),
                erase_after=erase_after,
            )
            if written is not None:
                previous, change = written
                result["changed"] += int(change.decision != previous)
                if change.decision not in (NORMAL, previous):
                    held.append((row["source"], row["thread_id"]))
        if len(rows) < PURGE_PAGE:
            break
        after = (rows[-1]["source"], rows[-1]["thread_id"])
    if held:
        from src.session_purge import withdraw_held_signals

        for source in dict.fromkeys(key[0] for key in held):
            withdraw_held_signals([key[1] for key in held if key[0] == source], source)
    return result


def _thresholds_redecide(
    config: SensitivityConfig,
    digest: str,
    snapshot: Mapping[str, Any],
    chunks: Sequence[Mapping[str, Any]],
    now: datetime,
) -> Callable[[Mapping[str, Any]], DecisionChange | None]:
    from src.session_sensitivity.builtin import _is_score, aggregate

    actions = actions_digest(config.actions)

    def compute(row: Mapping[str, Any]) -> DecisionChange | None:
        versions = row["versions"] or {}
        if (
            row["provider"] != BUILTIN
            or row["override_decision"] is not None
            or row["thresholds_version"] == 0
            or row["rated_at"] != snapshot["rated_at"]
            or versions.get("thresholds") == digest
            or versions.get("actions", actions) != actions
        ):
            return None
        scores = [(chunk["chars"], (chunk["details"] or {}).get("scores") or {}) for chunk in chunks]
        covered = {
            name: category
            for name, category in config.builtin_categories.items()
            if scores and all(_is_score(chunk.get(name)) for _chars, chunk in scores)
        }
        rated = (aggregate(scores, covered) or {}) if covered else {}
        stored, legacy = stored_categories(row["categories"])
        kept = {
            name: value
            for name, value in stored.items()
            if name in config.builtin_categories and name not in rated and name not in RULE_CATEGORIES
        }
        builtin = {**kept, **{name: value for name, value in rated.items() if name not in RULE_CATEGORIES}}
        complete = not missing_required(builtin, config.actions)
        decision = never_looser(
            row["decision"],
            decide({**builtin, **{name: stored[name] for name in RULE_CATEGORIES if name in stored}}, config.actions),
            running=_running(row["last_event_at"], config.quiet_minutes, now)
            or row["content_seen_at"] is None
            or legacy
            or not complete,
        )
        return DecisionChange(
            decision,
            categories={
                name: category_entry(name, value) for name, value in rated.items() if name not in RULE_CATEGORIES
            },
            versions={"thresholds": digest},
            dropped=tuple(
                name for name in (row["categories"] or {}) if name not in RULE_CATEGORIES and name not in builtin
            ),
        )

    return compute


def purge_not_saved(hold_days: int, *, now: datetime | None = None) -> dict[str, Any]:
    from app.instance_config import get_session_sensitivity_config
    from src.repositories import session_classification_repo

    result: dict[str, Any] = {"purged": 0, "failed": [], "deferred": 0}
    if hold_days <= 0:
        return result
    try:
        repo = session_classification_repo()
    except RequiresPostgresBackend:
        return result
    live = get_session_sensitivity_config()
    config = live or SensitivityConfig(erase_hold_days=hold_days)
    current_policy = None if live is None else _policy_digests(live)
    delay = erase_delay(config)
    now = now or datetime.now(UTC)
    after = None
    while True:
        rows = repo.due_for_purge(now, PURGE_PAGE, after)
        for row in rows:
            source, thread_id = row["source"], row["thread_id"]
            erase = {ANALYST_SOURCE: _purge_one, CHAT_SOURCE: _erase_chat}.get(source)
            if erase is None:
                continue
            with repo.erase_lock(source, thread_id):
                current = repo.get(source, thread_id)
                if not _still_due(current, now):
                    continue
                if current_policy is not None and _superseded(current, *current_policy):
                    result["deferred"] += 1
                    continue
                live = repo.latest_activity(source, thread_id)
                if _resumed(repo, current, live, delay, now) or _running(live, config.quiet_minutes, now):
                    result["deferred"] += 1
                    continue
                if erase(thread_id, current["user_id"], result["failed"]):
                    repo.mark_purged(source, thread_id)
                    repo.drop_provider_details(source, thread_id)
                    result["purged"] += 1
        if len(rows) < PURGE_PAGE:
            return result
        after = (rows[-1]["due_at"], rows[-1]["thread_id"])


def _still_due(current: dict[str, Any] | None, now: datetime) -> bool:
    if current is None or current.get("purged_at") is not None or current.get("user_id") is None:
        return False
    due = current.get("erase_due_at")
    return (current.get("override_decision") or current.get("decision")) == "erase" and due is not None and due <= now


def _policy_digests(config: SensitivityConfig) -> tuple[str, str]:
    from src.session_sensitivity.builtin import thresholds_digest

    return actions_digest(config.actions), thresholds_digest(config.builtin_categories)


def _superseded(current: Mapping[str, Any], actions: str, thresholds: str) -> bool:
    if current.get("override_decision") is not None:
        return False
    versions = current.get("versions") or {}
    if versions.get("actions", actions) != actions:
        return True
    return (
        current.get("provider") == BUILTIN
        and current.get("thresholds_version") != 0
        and bool(current.get("categories"))
        and versions.get("thresholds", thresholds) != thresholds
    )


def _resumed(repo: Any, current: dict[str, Any], live: datetime | None, delay: timedelta, now: datetime) -> bool:
    baseline = current["content_seen_at"] or current["rated_at"] or current["classified_at"]
    if live is None or baseline is None or live <= baseline:
        return False
    moved = live + delay
    if moved <= now:
        return False
    if moved != current["erase_due_at"]:
        repo.set_erase_due(current["source"], current["thread_id"], moved)
    return True


def _purge_one(thread_id: str, user_id: str, failed: list[str]) -> bool:
    from src.repositories import client_sessions_repo
    from src.session_purge import purge_session_analysis, purge_transcript_files

    mark = client_sessions_repo().mark_private(thread_id, user_id)
    if mark is None:
        failed.append(thread_id)
        return False
    if mark.batches_since is not None:
        from app.worker.kinds_private_batch_purge import enqueue_batch_purge

        try:
            enqueue_batch_purge(thread_id, user_id, mark.batches_since)
        except Exception:
            logger.warning("not_saved purge %s: could not queue the raw-batch purge", thread_id, exc_info=True)
            failed.append(thread_id)
            return False
    analysis = purge_session_analysis([thread_id, *mark.legacy_keys])
    files = purge_transcript_files(_uploaded_files(thread_id, user_id))
    if analysis.failed or files.failed:
        failed.append(thread_id)
        return False
    return True


def _uploaded_files(thread_id: str, user_id: str) -> list[str]:
    from src.repositories import usage_repo

    return usage_repo().session_files_for_owner(thread_id, user_id)


def _erase_chat(chat_id: str, user_id: str, failed: list[str]) -> bool:
    from src.session_purge import CHAT_SOURCE as PURGE_CHAT
    from src.session_purge import chat_transcript_name, purge_session_analysis, purge_transcript_files

    try:
        _erase_chat_content(chat_id)
    except RequiresPostgresBackend:
        failed.append(chat_id)
        return False
    except Exception:
        logger.warning("chat erase %s: content could not be removed", chat_id, exc_info=True)
        failed.append(chat_id)
        return False
    report = purge_session_analysis([chat_id], PURGE_CHAT)
    report.add(purge_transcript_files([f"{user_id}/{chat_transcript_name(chat_id)}"]))
    if report.failed:
        failed.append(chat_id)
        return False
    return True


def _erase_chat_content(chat_id: str) -> None:
    from app.chat.workdir import UPLOAD_STORAGE_FLAT, remove_upload_storage
    from src.repositories import (
        agent_runs_repo,
        chat_message_reactions_repo,
        chat_session_repo,
        chat_turn_outputs_repo,
        chat_upload_conversions_repo,
        chat_uploads_repo,
        session_classification_repo,
    )

    session_classification_repo().erase_chat_messages(chat_id, ERASED)
    chat_session_repo().set_title(chat_id, ERASED)
    agent_runs_repo().scrub_sessions([chat_id])
    chat_turn_outputs_repo().delete_for_session(chat_id)
    chat_message_reactions_repo().delete_for_session(chat_id)
    uploads = chat_uploads_repo()
    for upload in uploads.owned_by_chat(chat_id):
        email = str(upload["owner_email"])
        if upload.get("storage") == UPLOAD_STORAGE_FLAT:
            uploads.delete(owner_email=email, upload_id=str(upload["id"]))
            if uploads.get_by_filename(email, str(upload["filename"])) is None:
                remove_upload_storage(email, upload)
        else:
            remove_upload_storage(email, upload)
            uploads.delete(owner_email=email, upload_id=str(upload["id"]))
        chat_upload_conversions_repo().delete(str(upload["id"]))
    chat_upload_conversions_repo().delete_for_chat(chat_id)
