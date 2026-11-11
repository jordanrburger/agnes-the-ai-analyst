from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from app.instance_config import (
    get_agent_findings_config,
    get_session_analysis_clustering_config,
    get_session_analysis_findings_config,
)
from src.repositories import (
    RequiresPostgresBackend,
    agent_prompt_bindings_repo,
    agents_repo,
    jobs_repo,
    session_taxonomy_repo,
    session_topic_findings_repo,
)
from src.session_analysis.agent_findings import (
    AGENT_LOW_SUCCESS,
    AgentFindingThresholds,
    EditableInstructions,
    qualify,
)
from src.session_analysis.agent_findings import (
    evaluate as evaluate_agents,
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
    reconcile_repeat,
    repeats_topic,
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
        stats: dict[str, NodeStats] = {}
        parents: dict[str, str | None] = {}
        for level in FINDING_LEVELS:
            signals = findings.signal_stats(level=level, since=since, until=now)
            for row in taxonomy.node_health(level=level, since=since, until=now):
                if row["status"] != "active":
                    continue
                node_id = row["node_id"]
                stats[node_id] = _stats(level, row, signals.get(node_id, {}))
                parents[node_id] = row.get("parent_id")
                for kind, metrics in evaluate(stats[node_id], baseline, cfg).items():
                    holding[(node_id, kind)] = (level, metrics)
        last_run = _last_run(now)
        repeats = _repeats(holding, stats, parents)
        outcome = _apply(findings, holding, repeats=repeats, cfg=cfg, since=since, now=now, last_run=last_run)
        agent_cfg = get_agent_findings_config()
        if agent_cfg is not None:
            outcome["agents"] = _run_agents(
                findings, cfg=agent_cfg, since=since, now=now, last_run=_last_run(now, agents=True)
            )
    from app.worker.kinds_skill_draft import enqueue_after_findings

    enqueue_after_findings(now)
    return {"status": "ok", "baseline_conversations": baseline.conversations, **outcome}


_SOURCES = {"editor": "inline", "artifact": "artifact", "git": "git"}


def editable_instructions(agent_id: str) -> EditableInstructions:
    from src.personal_agent.provisioning import AGENT_INSTRUCTIONS, PREVIOUS_AGENT_INSTRUCTIONS, is_personal_agent

    agent = agents_repo().get_by_id(agent_id)
    if agent is None or agent.get("deleted_at") is not None:
        return EditableInstructions(None, "agent_missing")
    if agent.get("is_default"):
        return EditableInstructions(None, "default_agent")
    source = _SOURCES.get(agent_prompt_bindings_repo().get(agent_id)["source_mode"])
    if source is None:
        return EditableInstructions(None, "unknown_source")
    built_in = {"", AGENT_INSTRUCTIONS, *PREVIOUS_AGENT_INSTRUCTIONS}
    if source == "inline" and is_personal_agent(agent_id) and (agent.get("system_prompt") or "") in built_in:
        return EditableInstructions(None, "personal_agent_built_in")
    return EditableInstructions(source)


def _qualification(
    findings: Any,
    agent_id: str,
    metrics: dict[str, Any],
    *,
    topic_ids: list[str],
    since: datetime,
    until: datetime,
    now: datetime,
    cfg: AgentFindingThresholds,
) -> dict[str, Any]:
    explained_by = findings.agent_explained_by(
        agent_id=agent_id, topic_ids=topic_ids, since=since, until=until, recent=now - timedelta(days=cfg.window_days)
    )
    result = qualify(metrics, explained_by=explained_by, instructions=editable_instructions(agent_id), t=cfg)
    return {**result, "checked_at": now.isoformat()}


def _run_agents(
    findings: Any, *, cfg: AgentFindingThresholds, since: datetime, now: datetime, last_run: datetime | None
) -> dict[str, int]:
    holding = evaluate_agents(findings.agent_cells(since=since, until=now), cfg, subjects=findings.named_agents())
    latest = findings.latest_agent()
    counts = {"opened": 0, "held": 0, "resolved": 0, "qualified": 0}
    for agent_id in sorted({agent for agent, _ in latest} | set(holding)):
        current = latest.get((agent_id, AGENT_LOW_SUCCESS))
        action = reconcile(current, holds=agent_id in holding, now=now, window_days=cfg.window_days, last_run=last_run)
        if action == "resolve" and current is not None:
            findings.resolve(current["id"], now=now)
            counts["resolved"] += 1
            continue
        if action == "hold" and current is not None:
            findings.hold(current["id"], window_end=now, now=now)
            counts["held"] += 1
            if current["status"] == "open":
                fresh = {key: value for key, value in holding[agent_id].items() if not key.startswith("_")}
                qualification = _qualification(
                    findings,
                    agent_id,
                    fresh,
                    topic_ids=holding[agent_id]["_topic_ids"],
                    since=since,
                    until=now,
                    now=now,
                    cfg=cfg,
                )
                findings.qualify(current["id"], qualification=qualification, now=now)
                counts["qualified"] += int(qualification["qualifies"])
        elif action == "open":
            metrics = dict(holding[agent_id])
            topic_ids = metrics.pop("_topic_ids")
            qualification = _qualification(
                findings, agent_id, metrics, topic_ids=topic_ids, since=since, until=now, now=now, cfg=cfg
            )
            findings.open(
                agent_id=agent_id,
                kind=AGENT_LOW_SUCCESS,
                window_start=since,
                window_end=now,
                metrics=metrics,
                evidence=findings.agent_evidence(
                    agent_id=agent_id, topic_ids=topic_ids, since=since, until=now, limit=EVIDENCE_SAMPLE
                ),
                qualification=qualification,
                now=now,
            )
            counts["opened"] += 1
            counts["qualified"] += int(qualification["qualifies"])
    return counts


def _last_run(now: datetime, *, agents: bool = False) -> datetime | None:
    for job in jobs_repo().list(kind=FINDINGS_KIND, status="done", limit=20):
        result = (job.get("payload_json") or {}).get("result") or {}
        finished = job.get("finished_at")
        if agents and "agents" not in result:
            continue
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


def _repeats(
    holding: dict[tuple[str, str], tuple[str, dict[str, Any]]],
    stats: dict[str, NodeStats],
    parents: dict[str, str | None],
) -> set[tuple[str, str]]:
    repeats: set[tuple[str, str]] = set()
    for (node_id, kind), (level, _metrics) in holding.items():
        parent = parents.get(node_id)
        if level != "topic" or parent is None or (parent, kind) not in holding:
            continue
        if repeats_topic(stats[parent], stats[node_id], kind):
            repeats.add((parent, kind))
    return repeats


def _apply(
    findings: Any,
    holding: dict[tuple[str, str], tuple[str, dict[str, Any]]],
    *,
    repeats: set[tuple[str, str]],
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
        action = (
            reconcile_repeat(current)
            if key in repeats
            else reconcile(current, holds=key in holding, now=now, window_days=cfg.window_days, last_run=last_run)
        )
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
