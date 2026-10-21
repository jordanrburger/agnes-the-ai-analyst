from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from app.instance_config import get_session_analysis_clustering_config, get_session_analysis_findings_config
from src.repositories import (
    RequiresPostgresBackend,
    jobs_repo,
    session_taxonomy_repo,
    session_topic_findings_repo,
)
from src.session_analysis.topic_findings import (
    EVIDENCE_SAMPLE,
    FINDING_KINDS,
    FINDING_LEVELS,
    Baseline,
    FindingThresholds,
    NodeStats,
    evaluate,
    reconcile,
)

FINDINGS_KIND = "session-topic-findings"


def run(*, now: datetime | None = None) -> dict[str, Any]:
    cfg = get_session_analysis_findings_config()
    if cfg is None:
        return {"status": "skipped", "reason": "disabled"}
    if get_session_analysis_clustering_config() is None:
        return {"status": "skipped", "reason": "clustering_unavailable"}
    try:
        findings = session_topic_findings_repo()
        taxonomy = session_taxonomy_repo()
    except RequiresPostgresBackend:
        return {"status": "skipped", "reason": "requires_postgres_backend"}

    with findings.exclusive_run() as acquired:
        if not acquired:
            return {"status": "skipped", "reason": "already_running"}
        now = now or datetime.now(UTC)
        since = now - timedelta(days=cfg.window_days)
        baseline = Baseline(**findings.baseline(since=since, until=now))
        holding: dict[tuple[str, str], tuple[str, dict[str, Any]]] = {}
        for level in FINDING_LEVELS:
            signals = findings.signal_stats(level=level, since=since, until=now)
            for row in taxonomy.node_health(level=level, since=since, until=now):
                if row["status"] != "active":
                    continue
                for kind, metrics in evaluate(
                    _stats(level, row, signals.get(row["node_id"], {})), baseline, cfg
                ).items():
                    holding[(row["node_id"], kind)] = (level, metrics)
        outcome = _apply(findings, holding, cfg=cfg, since=since, now=now, last_run=_last_run(now))
    from app.worker.kinds_skill_draft import enqueue_after_findings

    enqueue_after_findings(now)
    return {"status": "ok", "baseline_conversations": baseline.conversations, **outcome}


def _last_run(now: datetime) -> datetime | None:
    for job in jobs_repo().list(kind=FINDINGS_KIND, status="done", limit=20):
        result = (job.get("payload_json") or {}).get("result") or {}
        finished = job.get("finished_at")
        if result.get("status") == "ok" and finished is not None and finished < now:
            return finished
    return None


def _stats(level: str, row: dict[str, Any], signals: dict[str, int]) -> NodeStats:
    return NodeStats(
        node_id=row["node_id"],
        level=level,
        conversations=row["conversations"],
        users=row["users"],
        succeeded=row["succeeded"],
        failures=row["failures"],
        behavioral_failures=row["behavioral_failures"],
        missing_knowledge_signals=signals.get("missing_signals", 0),
        missing_knowledge_users=signals.get("missing_users", 0),
        teaching_signals=signals.get("teaching_signals", 0),
        teaching_users=signals.get("teaching_users", 0),
    )


def _apply(
    findings: Any,
    holding: dict[tuple[str, str], tuple[str, dict[str, Any]]],
    *,
    cfg: FindingThresholds,
    since: datetime,
    now: datetime,
    last_run: datetime | None,
) -> dict[str, int]:
    latest = findings.latest()
    counts = {"opened": 0, "held": 0, "resolved": 0}
    for key in sorted(set(latest) | set(holding)):
        node_id, kind = key
        if kind not in FINDING_KINDS:
            continue
        current = latest.get(key)
        action = reconcile(current, holds=key in holding, now=now, window_days=cfg.window_days, last_run=last_run)
        if action == "resolve" and current is not None:
            findings.resolve(current["id"], now=now)
            counts["resolved"] += 1
        elif action == "hold" and current is not None:
            findings.hold(current["id"], window_end=now, now=now)
            counts["held"] += 1
        elif action == "open":
            level, metrics = holding[key]
            evidence = findings.evidence(
                level=level, node_id=node_id, kind=kind, since=since, until=now, limit=EVIDENCE_SAMPLE
            )
            findings.open(
                node_id=node_id,
                kind=kind,
                window_start=since,
                window_end=now,
                metrics=metrics,
                evidence=evidence,
                now=now,
            )
            counts["opened"] += 1
    return counts
