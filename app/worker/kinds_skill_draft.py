from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from app.instance_config import get_session_analysis_findings_config, get_value
from connectors.llm.exceptions import LLMError, LLMFormatError
from src.corporate_memory.retrieval import lexical_score
from src.corporate_memory.scope import MemoryReader
from src.observability.llm_context import llm_context
from src.repositories import (
    RequiresPostgresBackend,
    improvement_proposals_repo,
    memory_items_repo,
    session_topic_findings_repo,
)
from src.repositories.improvement_proposals_pg import STATUS_DRAFTED
from src.session_analysis.llm_model import extractor_model
from src.session_analysis.skill_checks import skill_apply_enabled
from src.session_analysis.skill_proposals import (
    DRAFT_MAX_TOKENS,
    DRAFT_SCHEMA,
    DRAFT_SYSTEM,
    MAX_DRAFTS_PER_RUN,
    MAX_FINDINGS_PER_RUN,
    MAX_MEMORY_ITEMS,
    MAX_QUESTIONS,
    MAX_SUCCEEDED_SAMPLES,
    ROUTE_SKILL,
    TARGET_KIND_SKILL,
    DraftInputs,
    ExistingSkill,
    Routing,
    SampleFacet,
    draft_prompt,
    draftable,
    failure_gate,
    parse_draft,
    proposal_payload,
    shortlist,
    target_ref,
    unusable_output,
)
from src.session_analysis.topic_findings import LOW_SUCCESS

logger = logging.getLogger(__name__)

SKILL_DRAFT_KIND = "skill-draft"


def enabled() -> bool:
    from app.switches import switch_value

    return get_session_analysis_findings_config() is not None and bool(switch_value("session_analysis_skill_proposals"))


def enqueue_after_findings(now: datetime) -> None:
    if not enabled():
        return
    from src.repositories import jobs_repo

    try:
        jobs_repo().enqueue(SKILL_DRAFT_KIND, {}, idempotency_key=f"{SKILL_DRAFT_KIND}:{now.date().isoformat()}")
    except Exception as exc:  # noqa: BLE001
        logger.warning("skill-draft: could not enqueue after Topic Findings: %s", exc)


class _Superseded(Exception):
    pass


def _model() -> str:
    value = get_value("session_analysis", "model", default="")
    return value.strip() if isinstance(value, str) else ""


def build_extractor() -> Any:
    from app.worker.kinds_session_facets import resolve_ai_config
    from connectors.llm import create_extractor_from_env_or_config

    return create_extractor_from_env_or_config(resolve_ai_config(_model() or None))


def _facet(row: dict[str, Any]) -> SampleFacet:
    return SampleFacet(
        task_label=str(row.get("task_label") or ""),
        task_summary=str(row.get("task_summary") or ""),
        improvement_suggestion=str(row.get("improvement_suggestion") or ""),
        failure_type=str(row.get("failure_type") or ""),
    )


def _readable_by_everyone(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    from src.sharepoint_access import dependencies
    from src.sharepoint_access.dependencies import SubjectKind
    from src.sharepoint_access.manifest import memory_revision_subject_id
    from src.sharepoint_access.scope import sp_enforced_now

    unrestricted = [item for item in items if not item.get("domain_ids")]
    if not sp_enforced_now():
        return unrestricted
    files = dependencies.file_sets(
        SubjectKind.MEMORY_REVISION, [memory_revision_subject_id(item) for item in unrestricted]
    )
    return [
        item
        for item in unrestricted
        if (found := files.get(memory_revision_subject_id(item))) is not None
        and not found.unknown
        and not found.files
    ]


def _memory(query: str) -> list[tuple[str, str]]:
    items = _readable_by_everyone(memory_items_repo().list_active_for_delivery(reader=MemoryReader(everyone=True)))
    scored = [(lexical_score(query, f"{i.get('title') or ''} {i.get('statement') or ''}"), i) for i in items]
    ranked = sorted((pair for pair in scored if pair[0] > 0), key=lambda pair: (-pair[0], str(pair[1]["id"])))
    return [(str(i.get("title") or ""), str(i.get("statement") or "")) for _, i in ranked[:MAX_MEMORY_ITEMS]]


def _inputs(finding: dict[str, Any], failed: list[SampleFacet], catalog: list[ExistingSkill]) -> DraftInputs:
    findings = session_topic_findings_repo()
    window = {"node_id": finding["node_id"], "since": finding["window_start"], "until": finding["window_end"]}
    query = f"{finding.get('node_name') or ''} {finding.get('node_description') or ''}"
    return DraftInputs(
        topic_name=str(finding.get("node_name") or ""),
        topic_description=str(finding.get("node_description") or ""),
        failed=failed,
        succeeded=[_facet(r) for r in findings.succeeded_samples(**window, limit=MAX_SUCCEEDED_SAMPLES)],
        questions=findings.missing_knowledge(**window, limit=MAX_QUESTIONS),
        memory=_memory(query),
        skills=shortlist(catalog, query),
    )


@dataclass
class _Drafter:
    given: Any = None
    built: Any = None
    unavailable: str | None = None
    calls: int = 0

    def can_call(self) -> bool:
        return self.calls < MAX_DRAFTS_PER_RUN and self.unavailable is None

    def extractor(self) -> Any:
        if self.given is not None:
            return self.given
        if self.built is None and self.unavailable is None:
            try:
                self.built = build_extractor()
            except Exception as exc:  # noqa: BLE001
                self.unavailable = str(exc)
                logger.warning("skill-draft: no LLM to draft with: %s", exc)
        return self.built

    def model(self) -> str:
        current = self.given if self.given is not None else self.built
        return extractor_model(current) if current is not None else ""


def store_floors() -> dict[str, int]:
    from app.instance_config import get_guardrails_min_body_chars, get_guardrails_min_description_chars

    return {"min_description": get_guardrails_min_description_chars(), "min_body": get_guardrails_min_body_chars()}


def _decide(drafter: _Drafter, finding: dict[str, Any], catalog: list[ExistingSkill]) -> Routing | None:
    failed = [_facet(r) for r in session_topic_findings_repo().facets_for(list(finding.get("evidence") or []))]
    gated = failure_gate([f.failure_type for f in failed])
    if gated is not None:
        return gated
    if not drafter.can_call():
        return None
    extractor = drafter.extractor()
    if extractor is None:
        return None
    drafter.calls += 1
    inputs = _inputs(finding, failed, catalog)
    try:
        with llm_context(workload="session_analysis", purpose="skill_draft", subject_id=finding["node_id"]):
            payload = extractor.extract_json(
                prompt=draft_prompt(inputs),
                max_tokens=DRAFT_MAX_TOKENS,
                json_schema=DRAFT_SCHEMA,
                schema_name="skill_draft",
                system=DRAFT_SYSTEM,
            )
    except LLMFormatError as exc:
        logger.warning("skill-draft: drafting call for finding %s returned no usable draft: %s", finding["id"], exc)
        return unusable_output()
    except LLMError as exc:
        logger.warning("skill-draft: drafting call for finding %s failed: %s", finding["id"], exc)
        return None
    return parse_draft(payload, inputs, **store_floors()) or unusable_output()


def _record(finding: dict[str, Any], routing: Routing, *, model: str, catalog_complete: bool, now: datetime) -> bool:
    findings = session_topic_findings_repo()
    record = routing.record(decided_at=now, model=model if routing.decided_by != "rule" else "")
    try:
        with findings.transaction() as conn:
            proposal_id = None
            if routing.route == ROUTE_SKILL and routing.draft is not None:
                payload = {
                    **proposal_payload(draft=routing.draft, routing=routing, finding=finding),
                    "overlap_checked": catalog_complete,
                }
                proposal = improvement_proposals_repo().create(
                    action=routing.draft.action,
                    subject=routing.draft.name,
                    payload=payload,
                    target_id=target_ref(routing.draft.target),
                    target_kind=TARGET_KIND_SKILL,
                    status=STATUS_DRAFTED if skill_apply_enabled() else None,
                    conn=conn,
                )
                proposal_id = proposal["id"]
            if not findings.set_routing(finding["id"], routing=record, proposal_id=proposal_id, now=now, conn=conn):
                raise _Superseded(finding["id"])
    except _Superseded:
        return False
    return True


def run(*, now: datetime | None = None, extractor: Any = None) -> dict[str, Any]:
    if not enabled():
        return {"status": "skipped", "reason": "disabled"}
    try:
        pending = [
            f
            for f in session_topic_findings_repo().undrafted(kind=LOW_SUCCESS, limit=MAX_FINDINGS_PER_RUN)
            if draftable(f)
        ]
    except RequiresPostgresBackend:
        return {"status": "skipped", "reason": "requires_postgres_backend"}
    if not pending:
        return {"status": "ok", "findings": 0}
    from src.skill_catalog import existing_skills

    catalog, catalog_complete = existing_skills()
    drafter = _Drafter(given=extractor)
    counts = {"findings": len(pending), "drafted": 0, "to_memory": 0, "held": 0, "undecided": 0, "superseded": 0}
    for finding in pending:
        routing = _decide(drafter, finding, catalog)
        if routing is None:
            counts["undecided"] += 1
            continue
        recorded = _record(
            finding, routing, model=drafter.model(), catalog_complete=catalog_complete, now=now or datetime.now(UTC)
        )
        if not recorded:
            counts["superseded"] += 1
            continue
        counts[{"skill": "drafted", "memory": "to_memory"}.get(routing.route, "held")] += 1
    result: dict[str, Any] = {"status": "ok", **counts}
    if drafter.unavailable:
        result["llm_unavailable"] = drafter.unavailable
    return result
