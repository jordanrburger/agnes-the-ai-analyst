"""Retention-based pruning of audit/activity trails.

``audit_log`` (B8) was the first trail to get a retention policy —
``prune_audit_log`` below, run daily by the scheduler (``audit-prune``,
``services/scheduler/__main__.py``) via ``POST /api/admin/run-audit-prune``
(``app/api/admin.py``). It stays standalone: its own job, its own endpoint,
its own 365-day default, unchanged by this module's generalization.

Track E3 Slice 1 generalizes the *pattern* — short-circuit on a non-positive
window, delete only the trail's own table, return a deleted-row count — to
the other unbounded trails: ``sync_history``, ``llm_usage``, and
``agent_scope_snapshots``. ``llm_calls`` (the LLM observability ledger,
design 2026-09-08) joined the same sweep later, Postgres-only — its pruner
resolves the repo itself (no ``src/repositories`` factory call site to
inject one) and returns ``0`` on a DuckDB-backed instance instead of
raising. Each is dispatched through :func:`prune_trail` /
:func:`run_retention_sweep`, wired to the scheduler as one daily
``retention-prune`` job (``POST /api/admin/run-retention-prune``) that
iterates every registered trail. Every trail's window defaults to **0 = keep
forever = off** — the sweep changes nothing until an admin explicitly sets
``retention.<trail>_days`` in ``instance.yaml``.

``usage_events`` already had its own opt-in retention knob
(``USAGE_EVENTS_RETENTION_DAYS`` / ``POST /api/admin/telemetry/prune``) before
this change; it keeps that standalone job (not folded into the
``retention-prune`` sweep, to avoid double-pruning the same table twice a
day) but now also honors ``retention.usage_events_days`` in
``instance.yaml`` as a config-file alternative to the env var — see
``app.instance_config.get_usage_events_retention_days``.

``chat_messages`` (privacy-sensitive) and the filesystem session JSONLs are
deliberately out of scope — see docs/observability.md.
"""

from __future__ import annotations

import logging
from typing import Any, Callable, Dict, Optional

logger = logging.getLogger(__name__)


def prune_audit_log(*, retention_days: int, repo: Optional[Any] = None) -> Dict[str, Any]:
    """Delete ``audit_log`` rows older than ``retention_days``.

    Args:
        retention_days: rows whose ``timestamp`` is older than this many
            days qualify. ``retention_days <= 0`` short-circuits to a
            no-op so operators can disable the prune cleanly (rows kept
            forever) without ripping the scheduler job.
        repo: injectable audit repo (tests); defaults to ``audit_repo()``.

    Returns ``{"pruned": int, "skipped": bool}``.
    """
    if retention_days <= 0:
        return {"pruned": 0, "skipped": True}

    if repo is None:
        from src.repositories import audit_repo

        repo = audit_repo()

    pruned = repo.prune_older_than(retention_days)
    logger.info(
        "audit-prune: removed %d audit_log row(s) older than %d days",
        pruned,
        retention_days,
    )
    return {"pruned": pruned, "skipped": False}


def prune_card_facts(retention_days: int) -> int:
    if retention_days <= 0:
        return 0
    from src.repositories import RequiresPostgresBackend, chat_card_facts_repo

    try:
        return int(chat_card_facts_repo().prune_older_than(retention_days))
    except RequiresPostgresBackend:
        return 0
    except Exception:
        logger.warning("audit-prune: chat card facts were not pruned", exc_info=True)
        return 0


# ---------------------------------------------------------------------------
# Track E3 Slice 1 — generalized per-trail dispatch
# ---------------------------------------------------------------------------


def _prune_sync_history(days: int, repo: Optional[Any] = None) -> int:
    if repo is None:
        from src.repositories import sync_state_repo

        repo = sync_state_repo()
    return repo.prune_history_older_than(days)


def _prune_llm_usage(days: int, repo: Optional[Any] = None) -> int:
    if repo is None:
        from src.repositories import llm_usage_repo

        repo = llm_usage_repo()
    return repo.prune_older_than(days)


def _prune_agent_scope_snapshots(days: int, repo: Optional[Any] = None) -> int:
    if repo is None:
        from src.repositories import agents_repo

        repo = agents_repo()
    return repo.prune_scope_snapshots_older_than(days)


def _prune_chat_feedback(days: int, repo: Optional[Any] = None) -> int:
    if repo is None:
        from src.repositories import RequiresPostgresBackend, chat_message_feedback_repo

        try:
            repo = chat_message_feedback_repo()
        except RequiresPostgresBackend:
            return 0  # the feedback table is Postgres-only; nothing to prune on DuckDB
    return repo.prune_older_than(days)


def _prune_llm_calls(days: int, repo: Optional[Any] = None) -> int:
    if repo is None:
        from src.repositories import RequiresPostgresBackend, chat_cap_refusals_repo, llm_calls_repo

        try:
            repo = llm_calls_repo()
            refusals = chat_cap_refusals_repo().prune_older_than(days)
        except RequiresPostgresBackend:
            return 0  # the ledger is Postgres-only; nothing to prune on DuckDB
        return repo.prune_older_than(days) + refusals
    return repo.prune_older_than(days)


def _prune_web_journeys(days: int, repo: Optional[Any] = None) -> int:
    if repo is None:
        from src.repositories import RequiresPostgresBackend, web_journeys_repo

        try:
            repo = web_journeys_repo()
        except RequiresPostgresBackend:
            return 0  # web_journey_samples is Postgres-only; nothing to prune on DuckDB
    return repo.prune_older_than(days)


def _prune_artifact_visits(days: int, repo: Optional[Any] = None) -> int:
    if repo is None:
        from src.repositories import RequiresPostgresBackend, artifact_visits_repo

        try:
            repo = artifact_visits_repo()
        except RequiresPostgresBackend:
            return 0
    return repo.prune_older_than(days)


def _prune_artifact_recent_opens(days: int, repo: Optional[Any] = None) -> int:
    if repo is None:
        from src.repositories import RequiresPostgresBackend, artifact_recent_opens_repo

        try:
            repo = artifact_recent_opens_repo()
        except RequiresPostgresBackend:
            return 0
    return repo.prune_older_than(days)


def _client_sessions_repo() -> Any | None:
    from src.repositories import RequiresPostgresBackend, client_sessions_repo

    try:
        return client_sessions_repo()
    except RequiresPostgresBackend:
        return None


def _prune_client_sessions(days: int, repo: Any | None = None) -> Any:
    from src.session_purge import purge_released_session_analysis

    repo = repo or _client_sessions_repo()
    if repo is None:
        return 0
    removed: list[str] = []
    pruned = repo.prune_sessions(days, removed=removed)
    report = purge_released_session_analysis(removed)
    if report.failed:
        return {"pruned": pruned, "failed": report.failed}
    return pruned


SESSION_ANALYSIS_ORPHAN_GRACE_DAYS = 7


def _prune_session_analysis_orphans(days: int, repo: Any | None = None) -> Any:
    from datetime import UTC, datetime, timedelta

    from src.session_purge import purge_orphaned_session_analysis

    report = purge_orphaned_session_analysis(datetime.now(UTC) - timedelta(days=days))
    if report.failed:
        return {"pruned": report.facets, "failed": report.failed}
    return report.facets


def _prune_session_not_saved(days: int, repo: Any | None = None) -> Any:
    from src.session_sensitivity_purge import purge_not_saved, redecide_stored

    redecide_stored()
    outcome = purge_not_saved(days)
    if outcome["failed"]:
        return {"pruned": outcome["purged"], "failed": outcome["failed"]}
    return outcome["purged"]


TELEMETRY_BATCH_RETENTION_DAYS = 7


def _prune_telemetry_batches(days: int, repo: Any | None = None) -> int:
    from datetime import UTC, datetime, timedelta

    repo = repo or _client_sessions_repo()
    return repo.drop_batches_before((datetime.now(UTC) - timedelta(days=days)).date()) if repo is not None else 0


def _prune_otlp_inbox(days: int, repo: Any | None = None) -> int:
    from datetime import UTC, datetime, timedelta

    from src.repositories import RequiresPostgresBackend, otlp_inbox_repo

    if repo is None:
        try:
            repo = otlp_inbox_repo()
        except RequiresPostgresBackend:
            return 0
    return repo.expire_failed(datetime.now(UTC) - timedelta(days=days))


NOTIFICATION_RETENTION_DAYS = 90


def _prune_notifications(days: int, repo: Any | None = None) -> int:
    if repo is None:
        from src.repositories import RequiresPostgresBackend, notifications_inbox_repo

        try:
            repo = notifications_inbox_repo()
        except RequiresPostgresBackend:
            return 0
    return repo.prune_older_than(days)


def _prune_session_transcripts(days: int, repo: Optional[Any] = None) -> Any:
    from src.session_purge import purge_expired_transcripts

    report = purge_expired_transcripts(days)
    if report.failed:
        return {"pruned": report.transcript_files, "failed": report.failed}
    return report.transcript_files


# ``{trail: prune_fn(days, repo=None) -> deleted_count}``. ``audit_log`` is
# deliberately NOT here — it keeps its own standalone job/endpoint
# (``prune_audit_log`` above); folding it in would change nothing
# functionally but would couple two independently-tested code paths for no
# benefit. ``usage_events`` is deliberately NOT here either — see the module
# docstring for why it stays on its pre-existing standalone job.
_TRAIL_PRUNERS: Dict[str, Callable[..., int]] = {
    "sync_history": _prune_sync_history,
    "llm_usage": _prune_llm_usage,
    "agent_scope_snapshots": _prune_agent_scope_snapshots,
    "llm_calls": _prune_llm_calls,
    "chat_feedback": _prune_chat_feedback,
    "web_journeys": _prune_web_journeys,
    "artifact_visits": _prune_artifact_visits,
    "artifact_recent_opens": _prune_artifact_recent_opens,
    "session_transcripts": _prune_session_transcripts,
    "telemetry_batches": _prune_telemetry_batches,
    "otlp_inbox": _prune_otlp_inbox,
    "client_sessions": _prune_client_sessions,
    "session_analysis_orphans": _prune_session_analysis_orphans,
    "session_not_saved": _prune_session_not_saved,
    "notifications": _prune_notifications,
}


def prune_trail(trail: str, *, retention_days: int, repo: Optional[Any] = None) -> Dict[str, Any]:
    """Prune one registered trail by name.

    Mirrors :func:`prune_audit_log`'s contract: ``retention_days <= 0``
    short-circuits to a no-op — the registered prune callable (and any
    injected ``repo``) is never touched — and the return shape is
    ``{"pruned": int, "skipped": bool}``, plus ``"failed": [store, ...]``
    from a trail that could not purge everything it found.

    Raises ``ValueError`` for a trail name not in :data:`_TRAIL_PRUNERS`
    (a programming error, not an operator-facing condition — callers pass
    trail names from a fixed internal registry, never user input).
    """
    if trail not in _TRAIL_PRUNERS:
        raise ValueError(f"unknown retention trail: {trail!r}")

    if retention_days <= 0:
        return {"pruned": 0, "skipped": True}

    outcome = _TRAIL_PRUNERS[trail](retention_days, repo)
    result = dict(outcome) if isinstance(outcome, dict) else {"pruned": outcome}
    logger.info(
        "retention-prune: removed %d %s row(s) older than %d days",
        result["pruned"],
        trail,
        retention_days,
    )
    return {**result, "skipped": False}


def run_retention_sweep(retention_days: Dict[str, int]) -> Dict[str, Dict[str, Any]]:
    """Dispatch a prune across every registered trail.

    Args:
        retention_days: ``{trail: days}``. A trail absent from this dict is
            treated as ``0`` (keep forever) — the same safe default as an
            explicit ``0``. Trails not in :data:`_TRAIL_PRUNERS` are
            ignored (forward-compatible with a caller passing extra keys).

    Returns ``{trail: {"pruned": int, "skipped": bool}}`` for every
    registered trail.
    """
    return {trail: prune_trail(trail, retention_days=retention_days.get(trail, 0)) for trail in _TRAIL_PRUNERS}
