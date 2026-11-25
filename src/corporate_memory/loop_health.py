from __future__ import annotations

from src.corporate_memory.knowledge_scope import author_scope, load_knowledge_groups
from src.corporate_memory.policy import OUTSIDE_LISTED_GROUPS_KEY
from src.corporate_memory.scope import MemoryReader

import json
from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any

from src.corporate_memory.check_budget import CHECK_WORKLOAD, budget_status
from src.corporate_memory.fast_path_report import fast_path_report
from src.corporate_memory.check_recovery import recovery_on
from src.corporate_memory.checks import BUDGET_REASON, check_queue
from src.corporate_memory.neighbour_checks import HOLD_RECHECK_PENDING, neighbour_hold
from src.corporate_memory.policy import fair_scoring
from src.corporate_memory.question_asks import loop_health as question_offer_health
from src.corporate_memory.review import auto_apply_verdict, evidence_withdrawn
from src.corporate_memory.withdrawal import keep_quoted_on
from src.repositories import (
    audit_repo,
    improvement_proposals_repo,
    jobs_repo,
    llm_calls_repo,
    memory_checks_repo,
    memory_signals_repo,
    user_group_members_repo,
)
from src.repositories.improvement_proposals_pg import STATUS_VERIFIED
from src.repositories.memory_signals_pg import KAI_MEMORY_SOURCE

STAGE_KINDS = (
    "session-facets",
    "brain-fast-path",
    "corporate-memory-improve",
    "corporate-memory-check",
    "corporate-memory-recheck",
)
RECENT_RUNS = 10
UNBACKED_LISTED = 100
PERSON = "waiting_on_person"
STUCK_BUDGET = "stuck_on_budget"
STUCK_UNCHECKED = "stuck_unchecked"
STUCK_NEIGHBOUR = "stuck_on_neighbour_recheck"
_MACHINE_KINDS = frozenset({"checking"})
LEXICAL_FALLBACK = "lexical"
QUESTION_ASK_WINDOW = timedelta(days=7)


def _summary(result: Any) -> dict[str, int | str]:
    if not isinstance(result, Mapping):
        return {}
    return {str(k): v for k, v in result.items() if isinstance(v, (int, str)) and not isinstance(v, bool)}


def _in_window(job: Mapping, since: datetime) -> bool:
    created = job.get("created_at")
    return isinstance(created, datetime) and created >= since


def _stage(kind: str, counts: Mapping[str, Mapping[str, int]], since: datetime) -> dict:
    recent = [job for job in jobs_repo().list(kind=kind, limit=RECENT_RUNS) if _in_window(job, since)]
    return {
        "kind": kind,
        "counts": dict(counts.get(kind) or {}),
        "recent": [
            {
                "status": job.get("status"),
                "created_at": job.get("created_at"),
                "finished_at": job.get("finished_at"),
                "error": job.get("error"),
                "summary": _summary((job.get("payload_json") or {}).get("result")),
            }
            for job in recent
        ],
    }


def _embeddings() -> dict:
    from src.ingest.embeddings import builtin_capability

    available = bool(builtin_capability())
    return {"available": available, "fallback": None if available else LEXICAL_FALLBACK}


def authors_outside_listed_groups() -> int:
    listed = load_knowledge_groups()
    if listed is None:
        return 0
    reader = MemoryReader.organisation()
    proposals = improvement_proposals_repo()
    flagged = proposals.open_with_payload_value(
        target_kind="memory", key=OUTSIDE_LISTED_GROUPS_KEY, value="true", reader=reader
    )
    members = user_group_members_repo()

    def still_outside(row: Mapping) -> bool:
        evidence = (proposals.get(row["id"], reader=reader) or {}).get("evidence") or []
        active = [e for e in evidence if e.get("withdrawn_at") is None]
        authors = {e["user_id"] for e in active if e.get("user_id")}
        if not authors:
            return bool(active)
        return any(author_scope(members.list_group_names_for_user(user), listed).outside_listed for user in authors)

    return sum(1 for row in flagged if still_outside(row))


def _review_group(row: Mapping) -> str | None:
    if row.get("needs_person"):
        return PERSON
    kind = row.get("check_kind")
    if kind in _MACHINE_KINDS or row.get("status") in ("drafted", "evaluating"):
        return None
    if row.get("target_kind") != "memory":
        return PERSON
    if kind == "queued":
        return STUCK_UNCHECKED
    if row.get("reason") == BUDGET_REASON:
        return STUCK_BUDGET
    return PERSON


def _since(row: Mapping, group: str) -> datetime | None:
    if group in (STUCK_BUDGET, STUCK_NEIGHBOUR) and row.get("finished_at"):
        return row["finished_at"]
    if group == PERSON:
        return row.get("created_at")
    return row.get("updated_at") or row.get("created_at")


def _bucket(rows: list[Mapping], group: str) -> dict:
    moments = [moment for moment in (_since(row, group) for row in rows) if moment is not None]
    return {"count": len(rows), "oldest_at": min(moments) if moments else None}


def _review_kinds() -> tuple[str, ...]:
    from app.switches import switch_value

    kinds = ("memory", "semantic_model")
    return (*kinds, "skill") if switch_value("session_analysis_skill_proposals") else kinds


def _awaiting_neighbour_recheck(row: Mapping) -> bool:
    if row.get("target_kind") != "memory" or row.get("status") != STATUS_VERIFIED or row.get("needs_person"):
        return False
    reader = MemoryReader.organisation()
    hold = neighbour_hold(memory_checks_repo().latest_evaluation(row["id"], reader=reader))
    if hold is None or hold.state != HOLD_RECHECK_PENDING or evidence_withdrawn(row["id"]):
        return False
    proposal = improvement_proposals_repo().get(row["id"], reader=reader)
    return proposal is not None and auto_apply_verdict(proposal) == "auto"


def review_work(config: Mapping | None = None) -> dict:
    rows = improvement_proposals_repo().open_review_rows(
        target_kinds=_review_kinds(), reader=MemoryReader.organisation()
    )
    fair = fair_scoring(dict(config or {}))
    buckets: dict[str, list[Mapping]] = {PERSON: [], STUCK_BUDGET: [], STUCK_UNCHECKED: []}
    if fair:
        buckets[STUCK_NEIGHBOUR] = []
    by_kind: dict[str, int] = {}
    for row in rows:
        by_kind[row["target_kind"]] = by_kind.get(row["target_kind"], 0) + 1
        group = _review_group(row)
        if group == PERSON and fair and _awaiting_neighbour_recheck(row):
            group = STUCK_NEIGHBOUR
        if group is not None:
            buckets[group].append(row)
    return {
        "open": len(rows),
        "open_by_kind": by_kind,
        **{group: _bucket(members, group) for group, members in buckets.items()},
        **({} if fair else {STUCK_NEIGHBOUR: None}),
    }


REREAD_ACTIONS = {"memory.evidence_kept": "kept", "memory.evidence_superseded": "withdrawn"}
REREAD_PAGE = 500


def _params(row: Mapping) -> Mapping:
    value = row.get("params")
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value, Mapping) else {}


def reread_evidence(since: datetime) -> dict[str, int]:
    out = {"kept": 0, "withdrawn": 0}
    cursor = None
    while True:
        rows, cursor = audit_repo().query(action_in=list(REREAD_ACTIONS), since=since, cursor=cursor, limit=REREAD_PAGE)
        for row in rows:
            field = REREAD_ACTIONS.get(str(row.get("action")))
            count = _params(row).get(field) if field else None
            if isinstance(count, int) and not isinstance(count, bool):
                out[field] += count
        if cursor is None:
            return out


def _question_asks(now: datetime) -> dict | None:
    from src.corporate_memory.question_inbox import health

    return health(since=now - QUESTION_ASK_WINDOW)


def pipeline(*, days: int, now: datetime, config: Mapping) -> dict:
    since = now - timedelta(days=days)
    signals = memory_signals_repo()
    counts = jobs_repo().counts_by_kind(list(STAGE_KINDS))
    cost = llm_calls_repo().cost_summary(since=since, by="purpose", workload=CHECK_WORKLOAD)
    budget = budget_status(config, now)
    return {
        "days": days,
        "stages": [_stage(kind, counts, since) for kind in STAGE_KINDS],
        "cost": [
            {
                "purpose": row.get("key"),
                "calls": int(row.get("calls") or 0),
                "cost_usd": float(row.get("cost_usd") or 0),
            }
            for row in cost
        ],
        "check_budget_usd": budget["budget_usd"],
        "check_spent_today_usd": budget["spent_usd"],
        "check_budget_state": budget["state"],
        "check_budget_resets_at": budget["resets_at"],
        "check_estimate_usd": budget["check_estimate_usd"],
        "check_budget_too_small": budget["too_small"],
        "checks_waiting": len(check_queue()),
        "signals": signals.volume_since(since, reader=MemoryReader.organisation()),
        "authors_outside_listed_groups": authors_outside_listed_groups(),
        "proposals_open": improvement_proposals_repo().impact_counts(
            since=since, until=now, reader=MemoryReader.organisation()
        )["open"],
        "judgement": improvement_proposals_repo().judgement_since(since, reader=MemoryReader.organisation()),
        "review_work": review_work(config) if recovery_on() else None,
        "embeddings": _embeddings(),
        "kai": signals.external_counts(source=KAI_MEMORY_SOURCE, reader=MemoryReader.organisation()),
        "captures": signals.capture_health(since=since, reader=MemoryReader.organisation()),
        "reread_evidence": reread_evidence(since) if keep_quoted_on() else None,
        "unbacked_evidence": improvement_proposals_repo().unbacked_evidence(
            limit=UNBACKED_LISTED, reader=MemoryReader.organisation()
        ),
        "question_offers": question_offer_health(since=since),
        "question_asks": _question_asks(now),
        "fast_path": fast_path_report(days=days, now=now),
    }
