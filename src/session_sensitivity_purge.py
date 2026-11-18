from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from src.repository_errors import RequiresPostgresBackend
from src.session_sensitivity.policy import SensitivityConfig, erase_delay

logger = logging.getLogger(__name__)

PURGE_PAGE = 200
ANALYST_SOURCE = "analyst"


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
    from src.session_sensitivity.builtin import aggregate, thresholds_digest
    from src.session_sensitivity.policy import NORMAL, decide, missing_required, never_looser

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
    held: list[str] = []
    after = None
    while True:
        rows = repo.scored_page(PURGE_PAGE, after)
        for row in rows:
            result["checked"] += 1
            versions = row["versions"] or {}
            if versions.get("thresholds") == digest:
                continue
            chunks = repo.chunk_details(row["source"], row["thread_id"])
            rated = aggregate(
                [(chunk["chars"], (chunk["details"] or {}).get("scores")) for chunk in chunks],
                config.builtin_categories,
            )
            if rated is None or missing_required(rated, config.actions):
                continue
            decision = never_looser(
                row["decision"],
                decide(rated, config.actions),
                running=_running(row["last_event_at"], config.quiet_minutes, now),
            )
            if repo.redecide(
                row["source"],
                row["thread_id"],
                decision=decision,
                was_decision=row["decision"],
                was_rated_at=row["rated_at"],
                erase_after=erase_after,
                categories={name: {"score": value.score, "decision": value.decision} for name, value in rated.items()},
                versions={**versions, "thresholds": digest},
            ):
                result["changed"] += int(decision != row["decision"])
                if decision not in (NORMAL, row["decision"]) and row["source"] == ANALYST_SOURCE:
                    held.append(row["thread_id"])
        if len(rows) < PURGE_PAGE:
            break
        after = (rows[-1]["source"], rows[-1]["thread_id"])
    if held:
        from src.session_purge import withdraw_held_signals

        withdraw_held_signals(held)
    return result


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
    delay = erase_delay(get_session_sensitivity_config() or SensitivityConfig(erase_hold_days=hold_days))
    now = now or datetime.now(UTC)
    after = None
    while True:
        rows = repo.due_for_purge(now, PURGE_PAGE, after)
        for row in rows:
            thread_id = row["thread_id"]
            if row["source"] != ANALYST_SOURCE:
                continue
            if _resumed(repo, row, delay, now):
                result["deferred"] += 1
                continue
            if _purge_one(thread_id, row["user_id"], result["failed"]):
                repo.drop_provider_details(row["source"], thread_id)
                repo.mark_purged(row["source"], thread_id)
                result["purged"] += 1
        if len(rows) < PURGE_PAGE:
            return result
        after = (rows[-1]["due_at"], rows[-1]["thread_id"])


def _resumed(repo: Any, row: dict[str, Any], delay: timedelta, now: datetime) -> bool:
    baseline = row["content_seen_at"] or row["rated_at"]
    live = repo.latest_activity(row["source"], row["thread_id"])
    if live is None or baseline is None or live <= baseline:
        return False
    moved = live + delay
    if moved <= now:
        return False
    if moved != row["due_at"]:
        repo.set_erase_due(row["source"], row["thread_id"], moved)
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
