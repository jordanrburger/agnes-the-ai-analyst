from __future__ import annotations

from src.observability.brain_step import Step, brain_step
from src.corporate_memory.agreement import AGREEMENT_KEY
from src.corporate_memory.scope import MemoryReader

import logging
from collections.abc import Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.engine import Connection

from app.instance_config import get_memory_config
from src.brain_score.access import may_use_persona
from src.brain_testing.context import current_test_run
from src.corporate_memory.check_adoption import adopt_checks
from src.anonymization import redact_contact_details
from src.corporate_memory.check_actor import CHECK_RUNNER_ACTOR
from src.corporate_memory.check_budget import CheckBudget, budget_usd
from src.corporate_memory.check_recovery import unrevised_recheck
from src.corporate_memory.check_summary import stopped_early
from src.corporate_memory.checks import request_item_rechecks, request_memory_checks
from src.corporate_memory.conflict_owner import decision_owner, is_conflict
from src.corporate_memory.neighbour_checks import neighbour_hold
from src.corporate_memory.payload import edited_fields, merged_payload
from src.corporate_memory.proposal_combine import COMBINABLE_ACTION, kept_reach, same_reach
from src.corporate_memory.policy import (
    DEFINED_TERMS_KEY,
    SCOPE_HELD_KEY,
    already_known,
    may_auto_apply,
    widened_scope,
)
from src.corporate_memory.policy import policy_decision as decide_policy
from src.corporate_memory.scope import KIND_GROUP, KIND_USER, SUGGESTED_SCOPE_KEY, Scope, suggested_persona
from src.corporate_memory.proposal_dependencies import manifest_blocks_auto, proposal_files
from src.corporate_memory.source_gaps import GAP_FIX
from src.knowledge_directive_scan import scan_for_agent_directives
from src.repositories import (
    improvement_proposals_repo,
    memory_checks_repo,
    memory_items_repo,
    user_groups_repo,
    users_repo,
)
from src.repositories.improvement_proposals_pg import (
    MERGED_FROM_KEY,
    PASSED_TO_OWNERS_KEY,
    OPEN_STATUSES,
    STATUS_APPLIED,
    STATUS_EVALUATING,
    STATUS_REJECTED,
    TARGET_KIND_MEMORY,
    TARGET_KIND_SOURCE_GAP,
)
from src.repositories.memory_items_pg import (
    ITEM_ACTIVE,
    VERIFICATION_UNVERIFIED,
    VERIFICATION_VERIFIED,
    new_item_id,
)
from src.semantic import annotation_review
from src.semantic.metric_owner_routes import owner_may_see
from src.session_analysis.skill_proposals import TARGET_KIND_SKILL
from src.sharepoint_access.dependencies import SubjectKind, record
from src.sharepoint_access.manifest import memory_revision_subject_id

logger = logging.getLogger(__name__)

REVISING_ACTIONS = frozenset({"create", "update", "resolve_conflict"})
POLICY_DECISIONS = frozenset({"review", "auto"})
CHECKS_QUEUED = "queued"
CHECKS_BUDGET_SPENT = "budget_spent"
CHECKS_WAITING = "waiting"
CHECKS_DISABLED = "disabled"
CHECKS_UNCHANGED = "unchanged"
MERGEABLE_ACTIONS = frozenset({COMBINABLE_ACTION, "update"})
AUTO_APPLY_SWEEP_SCAN = 500
AUTO_APPLY_SWEEP_LIMIT = 20
_sweep_cursor: dict[str, tuple[datetime, str] | None] = {"after": None}
RETIRED_DIRECTLY_NOTE = "Closed when the item was retired directly."
EVIDENCE_WITHDRAWN_GRACE = timedelta(days=7)
EVIDENCE_WITHDRAWN_NOTE = (
    "Closed automatically: its only evidence was withdrawn, and no new evidence arrived within 7 days."
)
ALREADY_KNOWN_NOTE = (
    "Closed automatically as already known: the assistant answered every check right without this item, "
    "and no better with it."
)
ALREADY_KNOWN_EARLY_NOTE = (
    "Closed automatically as already known: the assistant answered every check right without this item, "
    "so the check stopped before the runs with it finished."
)


CONTENT_HIDDEN = "content_hidden"
CONTENT_HIDDEN_MESSAGE = (
    "Brain Score found this answering as a person you may not view as, so only an admin who may view as them "
    "can read or decide it."
)


class ReviewError(Exception):
    def __init__(self, code: str, status: int, message: str | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.status = status
        self.message = message


def persona_hidden(proposal: Mapping[str, Any], actor_id: str | None) -> bool:
    persona = suggested_persona(proposal)
    return persona is not None and (not actor_id or not may_use_persona(actor_id, persona))


def hidden_among(proposals: Sequence[Mapping[str, Any]], actor_id: str | None) -> set[str]:
    verdicts: dict[str, bool] = {}
    for proposal in proposals:
        persona = suggested_persona(proposal)
        if persona is not None and persona not in verdicts:
            verdicts[persona] = persona_hidden(proposal, actor_id)
    return {str(p["id"]) for p in proposals if verdicts.get(suggested_persona(p) or "", False)}


def hidden_proposal_ids(proposal_ids: Sequence[str | None], actor_id: str | None) -> set[str]:
    wanted = [str(pid) for pid in dict.fromkeys(proposal_ids) if pid]
    if not wanted:
        return set()
    return hidden_among(improvement_proposals_repo().by_ids(wanted, reader=MemoryReader.organisation()), actor_id)


def _require_persona_visible(proposal: Mapping[str, Any], actor_id: str | None) -> None:
    if actor_id is not None and persona_hidden(proposal, actor_id):
        raise ReviewError(CONTENT_HIDDEN, 403, CONTENT_HIDDEN_MESSAGE)


def _suggested_person(action: str, payload: dict[str, Any], scope: Scope) -> bool:
    return (
        action == "create"
        and scope.kind == KIND_USER
        and str(scope) == payload.get(SUGGESTED_SCOPE_KEY)
        and not payload["domain_ids"]
        and users_repo().get_by_id(str(scope.user_id)) is not None
    )


def _narrowest(original: dict[str, Any], edits: dict[str, Any] | None) -> dict[str, Any] | None:
    suggested = original.get(SUGGESTED_SCOPE_KEY)
    if not suggested or (edits or {}).get("scope") or (edits or {}).get("audience"):
        return edits
    return {**(edits or {}), "scope": suggested}


def _validate(action: str, payload: dict[str, Any], actor_id: str | None = None) -> None:
    if action == "retire":
        return
    if not payload["statement"]:
        raise ReviewError("empty_statement", 422)
    try:
        scope = Scope.parse(payload["scope"])
    except ValueError:
        raise ReviewError("invalid_scope", 422) from None
    if not scope.organisational:
        if not _suggested_person(action, payload, scope):
            raise ReviewError("invalid_scope", 422)
        if not actor_id or not may_use_persona(actor_id, str(scope.user_id)):
            raise ReviewError("persona_not_viewable", 403)
    if scope.kind == KIND_GROUP and user_groups_repo().get(scope.group_id) is None:
        raise ReviewError("invalid_scope", 422)


def _require_curated(curated: set[str] | None, *domain_sets: Sequence[str]) -> None:
    if curated is None:
        return
    for domains in domain_sets:
        wanted = set(domains)
        if not wanted or not wanted <= curated:
            raise ReviewError("not_a_curator", 403)


def _lock_targets(conn: Connection, target: str, losers: list[str], curated: set[str] | None) -> dict[str, str]:
    if not target:
        raise ReviewError("target_not_active", 409)
    items = memory_items_repo()
    statuses = items.lock_items([target, *losers], conn=conn)
    domains = items.domain_ids_for(list(statuses), conn=conn, reader=MemoryReader.organisation())
    _require_curated(curated, *(domains.get(item_id, []) for item_id in statuses))
    if target not in statuses:
        raise ReviewError("target_not_active", 409)
    if any(loser not in statuses for loser in losers):
        raise ReviewError("unknown_conflict_item", 422)
    return statuses


def _add_item(conn: Connection, fields: dict[str, Any]) -> dict:
    return memory_items_repo().create_item(item_id=new_item_id(), provenance="proposal", conn=conn, **fields)


def _revise_or_add(
    conn: Connection, statuses: dict[str, str], target: str, fields: dict[str, Any], *, may_add_new: bool
) -> dict:
    if statuses[target] == ITEM_ACTIVE:
        return memory_items_repo().add_revision(target, conn=conn, **fields)
    if not may_add_new:
        raise ReviewError("target_not_active", 409)
    return _add_item(conn, fields)


def _apply(
    conn: Connection,
    proposal: dict[str, Any],
    payload: dict[str, Any],
    actor_id: str | None,
    curated: set[str] | None,
    may_add_new: bool,
    note: str | None = None,
) -> dict | None:
    items = memory_items_repo()
    retirement = {"by": actor_id, "proposal_id": proposal["id"]}
    action = proposal["action"]
    target: str = proposal.get("target_id") or ""
    fields = {
        "title": payload["title"] or proposal["subject"],
        "statement": payload["statement"],
        "entities": payload["entities"],
        "scope": payload["scope"],
        "domain_ids": payload["domain_ids"],
        "proposal_id": proposal["id"],
        "created_by": actor_id,
    }
    try:
        if action == "create":
            return _add_item(conn, fields)
        if action == "update":
            statuses = _lock_targets(conn, target, [], curated)
            return _revise_or_add(conn, statuses, target, fields, may_add_new=may_add_new)
        if action == "retire":
            statuses = _lock_targets(conn, target, [], curated)
            if statuses[target] == ITEM_ACTIVE:
                items.retire(target, note=note or payload.get("reason"), conn=conn, **retirement)
            return items.get(target, conn=conn, reader=MemoryReader.organisation())
        if action == "resolve_conflict":
            losers = list(dict.fromkeys(i for i in payload["conflict_item_ids"] if i != target))
            statuses = _lock_targets(conn, target, losers, curated)
            item = _revise_or_add(conn, statuses, target, fields, may_add_new=may_add_new)
            for loser in losers:
                items.retire(loser, conn=conn, **retirement)
            return item
    except LookupError as exc:
        raise ReviewError("target_not_active", 409) from exc
    except ValueError as exc:
        if str(exc).startswith("unknown_domain"):
            raise ReviewError("unknown_domain", 422) from exc
        raise
    raise ReviewError("unsupported_action", 422)


def _onto_shadows(conn: Connection, proposal: dict[str, Any]) -> dict[str, Any]:
    if current_test_run() is None or not proposal.get("target_id"):
        return proposal
    payload = dict(proposal.get("payload") or {})
    conflicts = [str(item_id) for item_id in payload.get("conflict_item_ids") or []]
    shadows = memory_items_repo().shadows_for_run([str(proposal["target_id"]), *conflicts], conn=conn)
    target = shadows.get(str(proposal["target_id"]), str(proposal["target_id"]))
    moved = [shadows.get(item_id, item_id) for item_id in conflicts]
    if target == proposal["target_id"] and moved == conflicts:
        return proposal
    if "conflict_item_ids" in payload:
        payload["conflict_item_ids"] = moved
    improvement_proposals_repo().retarget(str(proposal["id"]), target_id=target, payload=payload, conn=conn)
    return {**proposal, "target_id": target, "payload": payload}


def _locked_items(proposal: dict[str, Any], payload: dict[str, Any]) -> list[str]:
    target = str(proposal["target_id"])
    if proposal["action"] != "resolve_conflict":
        return [target]
    return [target, *(str(i) for i in payload.get("conflict_item_ids") or [] if i != target)]


def _record_revision_files(conn: Connection, item: dict[str, Any], proposal: dict[str, Any]) -> None:
    files = proposal_files(proposal)
    if not files.unknown:
        record(SubjectKind.MEMORY_REVISION, memory_revision_subject_id(item), files.files, conn=conn)


def _statement_edited(payload: dict[str, Any]) -> bool:
    return "statement" in (payload.get("edited_fields") or [])


def _verification_after_approval(proposal_id: str, payload: dict[str, Any]) -> str:
    if _statement_edited(payload):
        return VERIFICATION_UNVERIFIED
    latest = memory_checks_repo().latest_evaluation(proposal_id, reader=MemoryReader.organisation())
    if latest is not None and latest.get("status") == VERIFICATION_VERIFIED:
        return VERIFICATION_VERIFIED
    return VERIFICATION_UNVERIFIED


@contextmanager
def _within(conn: Connection | None) -> Iterator[Connection]:
    if conn is not None:
        yield conn
        return
    with memory_items_repo().transaction() as own:
        yield own


def _target_scope(proposal: dict[str, Any], conn: Connection | None = None) -> str | None:
    target = proposal.get("target_id")
    if not target:
        return None
    item = memory_items_repo().get(str(target), conn=conn, reader=MemoryReader.organisation())
    return str(item["scope"]) if item else None


def _reach(item: dict[str, Any]) -> tuple[str, frozenset[str]]:
    return str(item.get("scope") or ""), frozenset(str(d) for d in item.get("domain_ids") or [])


def _reach_of(proposal: dict[str, Any], conn: Connection) -> tuple[str, frozenset[str]] | None:
    target = proposal.get("target_id")
    if not target:
        return None
    item = memory_items_repo().get(str(target), conn=conn, reader=MemoryReader.organisation())
    return _reach(item) if item else None


def _withdrawn_at(conn: Connection, proposal_id: str) -> datetime | None:
    reader = MemoryReader.organisation()
    return improvement_proposals_repo().evidence_withdrawn_at([proposal_id], reader=reader, conn=conn).get(proposal_id)


def _neighbour_held(proposal_id: str) -> bool:
    latest = memory_checks_repo().latest_evaluation(proposal_id, reader=MemoryReader.organisation())
    return neighbour_hold(latest) is not None


def _withdrawn_long_enough(conn: Connection, proposal_id: str) -> bool:
    if (get_memory_config() or {}).get("approval_policy") != "auto":
        return False
    withdrawn = _withdrawn_at(conn, proposal_id)
    return withdrawn is not None and withdrawn <= datetime.now(UTC) - EVIDENCE_WITHDRAWN_GRACE


def _autopilot_allows(conn: Connection, proposal: dict[str, Any], decision: str) -> bool:
    from src.corporate_memory.autopilot import HELD_CONFLICT, autopilot_on, held_for_people
    from src.corporate_memory.conflict_reports import SCREENED_KEY

    if not autopilot_on() or _withdrawn_at(conn, proposal["id"]) is not None:
        return False
    held = held_for_people(
        proposal, target_scope=_target_scope(proposal, conn), manifest_unknown=manifest_blocks_auto(proposal)
    )
    if held == HELD_CONFLICT and decision == "reject":
        payload = proposal.get("payload") or {}
        agreement = payload.get(AGREEMENT_KEY)
        lost = isinstance(agreement, dict) and bool(agreement.get("lost_to"))
        return lost or not payload.get(SCREENED_KEY)
    return held is None


def _policy_allows(conn: Connection, proposal: dict[str, Any], actor_id: str | None, decision: str) -> bool:
    from src.corporate_memory.autopilot import AUTOPILOT_ACTOR

    if actor_id == AUTOPILOT_ACTOR:
        return _autopilot_allows(conn, proposal, decision)
    if decision == "reject":
        latest = memory_checks_repo().latest_evaluation(proposal["id"], reader=MemoryReader.organisation())
        return actor_id is None and (
            already_known(proposal, get_memory_config(), latest) or _withdrawn_long_enough(conn, proposal["id"])
        )
    if _withdrawn_at(conn, proposal["id"]) is not None or _neighbour_held(proposal["id"]):
        return False
    owner = decision_owner(proposal, conn=conn)
    if is_conflict(proposal) and (owner is None or actor_id != owner):
        return False
    verdict = decide_policy(
        proposal,
        get_memory_config(),
        manifest_unknown=manifest_blocks_auto(proposal),
        owner=owner if actor_id == owner else None,
        target_scope=_target_scope(proposal, conn),
    )
    return verdict == "auto"


def _store_step(result: dict, proposal_id: str, *args: Any, **kwargs: Any) -> Step:
    item = result.get("item") or {}
    return Step(
        decision=str(kwargs.get("decision") or ""),
        reason=str(result.get("decided_as") or "") or None,
        subject_ids=[proposal_id, str(item.get("id") or "")],
        counts={"revision": int(item["current_revision"])} if item.get("current_revision") is not None else {},
    )


@brain_step("store", _store_step)
def decide(
    proposal_id: str,
    *,
    decision: str,
    actor_id: str | None,
    note: str | None = None,
    edits: dict[str, Any] | None = None,
    policy_decision: str = "review",
    curated: set[str] | None = None,
    owned_metric_ids: frozenset[str] = frozenset(),
    owner_domain_ids: frozenset[str] = frozenset(),
    within: Connection | None = None,
    expected_statement: str | None = None,
    expected_title: str | None = None,
    as_new_item: bool = False,
    skill_applied: dict[str, Any] | None = None,
) -> dict:
    from src.corporate_memory.autopilot import AUTOPILOT_ACTOR

    if decision not in ("approve", "reject"):
        raise ReviewError("invalid_decision", 422)
    if policy_decision not in POLICY_DECISIONS:
        raise ReviewError("invalid_policy_decision", 422)
    proposals = improvement_proposals_repo()
    items = memory_items_repo()
    admin = curated is None
    item = None
    widened_from: str | None = None
    semantic = None
    recheck: str | None = None
    reach_changed = False
    closed_request: dict[str, Any] | None = None
    retired: list[str] = []
    with _within(within) as conn:
        _lock_conflict_request(conn, proposal_id)
        proposal = proposals.lock(proposal_id, conn=conn)
        if proposal is None:
            raise ReviewError("proposal_not_found", 404)
        if policy_decision != "auto":
            _require_persona_visible(proposal, actor_id)
        original = proposal["payload"] or {}
        as_owner = curated is not None and owner_may_see(owned_metric_ids, proposal, readable_domains=owner_domain_ids)
        if as_owner:
            curated = None
        if curated is not None and original.get("admin_only") is True:
            raise ReviewError("not_a_curator", 403)
        _require_curated(curated, original.get("domain_ids") or [])
        if proposal["status"] not in OPEN_STATUSES:
            raise ReviewError("proposal_not_open", 409)
        kind = proposal.get("target_kind") or TARGET_KIND_MEMORY
        if kind == TARGET_KIND_MEMORY and decision == "approve":
            proposal = _onto_shadows(conn, proposal)
            original = proposal["payload"] or {}
        if kind == annotation_review.TARGET_KIND:
            semantic = _decide_semantic(
                conn,
                proposal,
                decision=decision,
                actor_id=actor_id,
                note=note,
                edits=edits,
                policy_decision=policy_decision,
                curated=curated,
            )
        elif kind == TARGET_KIND_SOURCE_GAP:
            _dismiss_source_gap(conn, proposal, decision=decision, actor_id=actor_id, note=note, curated=curated)
        elif kind == TARGET_KIND_SKILL:
            _decide_skill(
                conn,
                proposal,
                decision=decision,
                actor_id=actor_id,
                note=note,
                curated=curated,
                applied=skill_applied,
            )
        elif kind != TARGET_KIND_MEMORY:
            raise ReviewError("unsupported_target_kind", 422)
        else:
            if decision == "approve" and edits and "new_text" in edits:
                raise ReviewError("fields_not_editable", 422)
            if decision == "approve" or actor_id == AUTOPILOT_ACTOR:
                _require_unchanged(proposal, expected_statement, expected_title)
                edits = _narrowest(original, edits)
            payload = merged_payload(original, edits) if decision == "approve" else original
            if decision == "approve":
                payload["edited_fields"] = edited_fields(original, payload) if edits else []
                if "statement" in payload["edited_fields"] and not original.get("original_statement"):
                    payload["original_statement"] = original.get("statement")
            if decision == "approve":
                _require_curated(curated, payload["domain_ids"])
            findings = [f.to_dict() for f in scan_for_agent_directives(str(payload.get("statement") or ""))]
            rechecked = {
                **proposal,
                "payload": payload,
                "directive_findings": findings,
                "evidence": proposals.evidence_rows(proposal_id, conn=conn, reader=MemoryReader.organisation()),
            }
            if policy_decision == "auto" and not _policy_allows(conn, rechecked, actor_id, decision):
                raise ReviewError("policy_declined", 409)
            if decision == "approve":
                _validate(proposal["action"], payload, actor_id)
                if proposal.get("target_id"):
                    items.lock_items(_locked_items(proposal, payload), conn=conn)
                widened_from = widened_scope({**proposal, "payload": payload}, _target_scope(proposal, conn))
                if widened_from is not None and not admin:
                    raise ReviewError("widening_needs_admin", 403)
                before = _reach_of(proposal, conn)
                item = _apply(conn, proposal, payload, actor_id, curated, may_add_new=as_new_item, note=note)
                reach_changed = before is not None and item is not None and before != _reach_of(proposal, conn)
                retired = _retired_by(proposal, payload)
                if item is not None and proposal["action"] in REVISING_ACTIONS:
                    _record_revision_files(conn, item, rechecked)
                    verification = _verification_after_approval(proposal_id, payload)
                    items.set_verification(item["id"], verification, conn=conn)
                    item = {**item, "verification": verification}
                    if _statement_edited(payload):
                        recheck = item["id"]
            adopt_checks(conn, proposal={**proposal, "payload": payload}, item=item, decision=decision)
            proposals.mark_decided(
                proposal_id,
                status=STATUS_APPLIED if decision == "approve" else STATUS_REJECTED,
                decided_by=actor_id,
                note=note,
                policy_decision=policy_decision,
                payload=payload,
                directive_findings=findings,
                conn=conn,
            )
            if is_conflict(proposal):
                closed_request = _close_conflict_request(
                    conn, proposal_id, decision, actor_id, policy_decision, payload.get(AGREEMENT_KEY)
                )
    if closed_request is not None:
        _announce_closed(closed_request, actor_id)
    if (
        item is not None
        and decision == "approve"
        and proposal.get("target_kind", TARGET_KIND_MEMORY) == TARGET_KIND_MEMORY
    ):
        from src.corporate_memory.question_decide import announce_applied_answer

        announce_applied_answer(proposal_id, item, actor_id)
    if semantic is not None:
        annotation_review.after_decision(semantic, actor_id=actor_id, decided_as=_decided_as(actor_id, as_owner))
    if recheck is not None:
        request_item_rechecks([recheck])
    if reach_changed:
        from src.brain_pages.access import close_pages_showing
        from src.brain_pages.sync import request_sync

        close_pages_showing([str(proposal["target_id"])])
        request_sync()
    if within is None:
        from src.corporate_memory.promotion import settle_promotions_quietly

        settle_promotions_quietly()
        _forget_graph_records(retired)
    return {
        "proposal": proposals.get(proposal_id, reader=MemoryReader.organisation()),
        "item": item,
        "annotation": semantic.annotation if semantic is not None else None,
        "decided_as": "policy" if policy_decision == "auto" else _decided_as(actor_id, as_owner),
        "widened_from": widened_from,
    }


def _retired_by(proposal: dict[str, Any], payload: dict[str, Any]) -> list[str]:
    target = str(proposal.get("target_id") or "")
    if proposal["action"] == "retire":
        return [target] if target else []
    if proposal["action"] == "resolve_conflict":
        return [str(i) for i in dict.fromkeys(payload.get("conflict_item_ids") or []) if str(i) != target]
    return []


def _forget_graph_records(item_ids: Sequence[str]) -> None:
    from src.record_route import forget_source_record

    for item_id in item_ids:
        forget_source_record("memory", item_id)


def _same_statement(left: Any, right: Any) -> bool:
    return " ".join(str(left or "").split()) == " ".join(str(right or "").split())


def _require_unchanged(proposal: dict[str, Any], expected_statement: str | None, expected_title: str | None) -> None:
    payload = proposal["payload"] or {}
    if expected_statement is not None and not _same_statement(expected_statement, payload.get("statement")):
        raise ReviewError("statement_changed", 409)
    current_title = payload.get("title") or proposal["subject"]
    if expected_title is not None and not _same_statement(expected_title, current_title):
        raise ReviewError("statement_changed", 409)


def _checks_request_outcome(proposal_id: str) -> str:
    config = get_memory_config()
    if config is not None and budget_usd(config) > 0 and CheckBudget(config).spent():
        return CHECKS_BUDGET_SPENT
    status = request_memory_checks([proposal_id]).get("status")
    if status == "queued":
        return CHECKS_QUEUED
    return CHECKS_DISABLED if status == "disabled" else CHECKS_WAITING


def edit_statement(
    proposal_id: str,
    *,
    expected_statement: str,
    statement: str,
    title: str | None = None,
    expected_title: str | None = None,
    discard_original: bool = False,
    curated: set[str] | None = None,
    actor_id: str | None = None,
) -> dict:
    if discard_original and curated is not None:
        raise ReviewError("admin_only_option", 403)
    proposals = improvement_proposals_repo()
    discarded_only = False
    with memory_items_repo().transaction() as conn:
        proposal = proposals.lock(proposal_id, conn=conn)
        if proposal is None:
            raise ReviewError("proposal_not_found", 404)
        _require_persona_visible(proposal, actor_id)
        original = proposal["payload"] or {}
        if curated is not None and original.get("admin_only") is True:
            raise ReviewError("not_a_curator", 403)
        _require_curated(curated, original.get("domain_ids") or [])
        if (proposal.get("target_kind") or TARGET_KIND_MEMORY) != TARGET_KIND_MEMORY:
            raise ReviewError("unsupported_target_kind", 422)
        if proposal["status"] not in OPEN_STATUSES:
            raise ReviewError("proposal_not_open", 409)
        if proposal["status"] == STATUS_EVALUATING:
            raise ReviewError("proposal_evaluating", 409)
        _require_unchanged(proposal, expected_statement, expected_title)
        payload = merged_payload(
            original,
            {
                "statement": redact_contact_details(statement),
                "title": redact_contact_details(title) if title is not None else None,
            },
        )
        if not payload["statement"]:
            raise ReviewError("empty_statement", 422)
        edited = edited_fields(original, payload)
        payload.pop("original_statement", None)
        if not discard_original and "statement" in edited:
            payload["original_statement"] = original.get("original_statement") or original.get("statement")
        elif not discard_original and original.get("original_statement"):
            payload["original_statement"] = original["original_statement"]
        if not edited and discard_original and original.get("original_statement"):
            proposals.drop_payload_key(proposal_id, "original_statement", conn=conn)
            discarded_only = True
        elif not edited:
            raise ReviewError("nothing_to_edit", 422)
        else:
            findings = [f.to_dict() for f in scan_for_agent_directives(payload["statement"])]
            proposals.requeue_with_payload(proposal_id, payload=payload, directive_findings=findings, conn=conn)
            retired = memory_checks_repo().retire_checks(
                proposal_id=proposal_id, created_by=CHECK_RUNNER_ACTOR, conn=conn
            )
    if discarded_only:
        return {
            "proposal": proposals.get(proposal_id, reader=MemoryReader.organisation()),
            "edited": [],
            "retired_checks": 0,
            "discarded_original": True,
            "checks": CHECKS_UNCHANGED,
        }
    return {
        "proposal": proposals.get(proposal_id, reader=MemoryReader.organisation()),
        "edited": edited,
        "retired_checks": retired,
        "discarded_original": discard_original,
        "checks": _checks_request_outcome(proposal_id),
    }


def merge_refusal(keep: dict[str, Any], other: dict[str, Any]) -> ReviewError | None:
    if keep["id"] == other["id"]:
        return ReviewError("same_proposal", 422)
    for proposal in (keep, other):
        if (proposal.get("target_kind") or TARGET_KIND_MEMORY) != TARGET_KIND_MEMORY:
            return ReviewError("unsupported_target_kind", 422)
        if proposal["status"] not in OPEN_STATUSES:
            return ReviewError("proposal_not_open", 409)
        if proposal["status"] == STATUS_EVALUATING:
            return ReviewError("proposal_evaluating", 409)
    kept, merged = keep["payload"] or {}, other["payload"] or {}
    domains = list(kept.get("domain_ids") or [])
    if not domains or set(domains) != set(merged.get("domain_ids") or []):
        return ReviewError("different_domains", 422)
    if not same_reach(merged, domains, str(kept.get("scope") or "all")) or kept.get("admin_only") is True:
        return ReviewError("different_scope", 422)
    if (
        keep["action"] not in MERGEABLE_ACTIONS
        or (keep["action"], keep.get("target_id")) != (other["action"], other.get("target_id"))
        or is_conflict(keep)
        or is_conflict(other)
    ):
        return ReviewError("not_mergeable", 422)
    return None


def _rewrite(
    conn: Connection,
    proposal: dict[str, Any],
    *,
    statement: str,
    title: str | None,
    extra: dict[str, Any],
    keep_original: bool,
) -> None:
    original = proposal["payload"] or {}
    payload = merged_payload(
        original,
        {
            "statement": redact_contact_details(statement),
            "title": redact_contact_details(title) if title is not None else None,
        },
    )
    if not payload["statement"]:
        raise ReviewError("empty_statement", 422)
    if keep_original and "statement" in edited_fields(original, payload) and not original.get("original_statement"):
        payload["original_statement"] = original.get("statement")
    payload.update(extra)
    findings = [f.to_dict() for f in scan_for_agent_directives(payload["statement"])]
    improvement_proposals_repo().requeue_with_payload(
        proposal["id"], payload=payload, directive_findings=findings, conn=conn
    )


def merge_proposals(
    keep_id: str,
    other_id: str,
    *,
    statement: str,
    expected_statement: str,
    expected_other_statement: str,
    title: str | None = None,
    actor_id: str | None,
    curated: set[str] | None = None,
) -> dict:
    proposals = improvement_proposals_repo()
    checks = memory_checks_repo()
    with memory_items_repo().transaction() as conn:
        locked = {pid: proposals.lock(pid, conn=conn) for pid in sorted({keep_id, other_id})}
        keep, other = locked.get(keep_id), locked.get(other_id)
        if keep is None or other is None:
            raise ReviewError("proposal_not_found", 404)
        for proposal in (keep, other):
            _require_persona_visible(proposal, actor_id)
            payload = proposal["payload"] or {}
            if curated is not None and payload.get("admin_only") is True:
                raise ReviewError("not_a_curator", 403)
            _require_curated(curated, payload.get("domain_ids") or [])
        refusal = merge_refusal(keep, other)
        if refusal is not None:
            raise refusal
        if not _same_statement(expected_statement, (keep["payload"] or {}).get("statement")) or not _same_statement(
            expected_other_statement, (other["payload"] or {}).get("statement")
        ):
            raise ReviewError("statement_changed", 409)
        kept, merged = keep["payload"] or {}, other["payload"] or {}
        extra = {
            MERGED_FROM_KEY: [*(kept.get(MERGED_FROM_KEY) or []), other_id],
            "entities": list(dict.fromkeys([*(kept.get("entities") or []), *(merged.get("entities") or [])])),
            "reason": " ".join(part for part in (kept.get("reason"), merged.get("reason")) if part),
            **kept_reach(kept, merged),
        }
        defined_terms = sorted({*(kept.get(DEFINED_TERMS_KEY) or []), *(merged.get(DEFINED_TERMS_KEY) or [])})
        if defined_terms:
            extra[DEFINED_TERMS_KEY] = defined_terms
        if kept.get(SCOPE_HELD_KEY) or merged.get(SCOPE_HELD_KEY):
            extra[SCOPE_HELD_KEY] = True
        handed_off = kept.get(PASSED_TO_OWNERS_KEY) or merged.get(PASSED_TO_OWNERS_KEY)
        if handed_off:
            extra[PASSED_TO_OWNERS_KEY] = handed_off
        _rewrite(conn, keep, statement=statement, title=title, extra=extra, keep_original=True)
        moved = proposals.move_evidence(other_id, keep_id, conn=conn)
        checks.move_authored_checks(other_id, keep_id, runner=CHECK_RUNNER_ACTOR, conn=conn)
        retired = checks.retire_checks(proposal_id=keep_id, created_by=CHECK_RUNNER_ACTOR, conn=conn)
        retired += checks.retire_checks(proposal_id=other_id, conn=conn)
        proposals.mark_merged(other_id, into=keep_id, decided_by=actor_id, conn=conn)
    return {
        "proposal": proposals.get(keep_id, reader=MemoryReader.organisation()),
        "merged": other_id,
        "moved_evidence": moved,
        "retired_checks": retired,
        "checks": _checks_request_outcome(keep_id),
    }


def combine_into(
    proposal_id: str,
    *,
    statement: str,
    title: str,
    expected_statement: str,
    domain_ids: Sequence[str],
    scope: str,
    reason: str,
    entities: Sequence[str],
    audience_hint: str | None,
    evidence: Sequence[dict[str, Any]],
) -> bool:
    proposals = improvement_proposals_repo()
    with memory_items_repo().transaction() as conn:
        proposal = proposals.lock(proposal_id, conn=conn)
        if proposal is None or proposal["status"] not in OPEN_STATUSES or proposal["status"] == STATUS_EVALUATING:
            return False
        payload = proposal["payload"] or {}
        if not same_reach(payload, domain_ids, scope) or not _same_statement(
            expected_statement, payload.get("statement")
        ):
            return False
        if not _same_statement(statement, payload.get("statement")):
            extra = {
                "reason": " ".join(part for part in (payload.get("reason"), reason) if part),
                "entities": list(dict.fromkeys([*(payload.get("entities") or []), *entities])),
                **kept_reach(payload, {"audience_hint": audience_hint}),
            }
            _rewrite(conn, proposal, statement=statement, title=title, extra=extra, keep_original=False)
            memory_checks_repo().retire_checks(proposal_id=proposal_id, created_by=CHECK_RUNNER_ACTOR, conn=conn)
        proposals.add_evidence(proposal_id, evidence, conn=conn)
    return True


def _lock_conflict_request(conn: Connection, proposal_id: str) -> None:
    from src.repositories import decision_requests_repo

    decision_requests_repo().lock_memory_conflict(conn, proposal_id)


def lock_for_decision(conn: Connection, proposal_id: str) -> dict[str, Any] | None:
    _lock_conflict_request(conn, proposal_id)
    proposal = improvement_proposals_repo().lock(proposal_id, conn=conn)
    if proposal is not None and proposal.get("target_id"):
        memory_items_repo().lock_items(_locked_items(proposal, proposal.get("payload") or {}), conn=conn)
    return proposal


def _close_conflict_request(
    conn: Connection,
    proposal_id: str,
    decision: str,
    actor_id: str | None,
    policy_decision: str,
    agreement: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    from src.repositories import decision_requests_repo

    if agreement and agreement.get("note"):
        note = f"Settled by agreement: {agreement['note']}"
    elif policy_decision == "auto":
        note = "Applied automatically: the newer statement came from the knowledge's owner."
    elif decision == "approve":
        note = "Resolved in memory review: the newer statement was applied."
    else:
        note = "Resolved in memory review: the item in memory was kept."
    return decision_requests_repo().close_memory_conflict(conn, proposal_id, actor_id=actor_id, note=note)


def _announce_closed(request: dict[str, Any], actor_id: str | None) -> None:
    from src.company_decisions import request_notify

    request_notify.resolved(request, None, actor_id)


def _decided_as(actor_id: str | None, as_owner: bool) -> str:
    if actor_id is None:
        return "policy"
    return "metric_owner" if as_owner else "admin"


def _dismiss_source_gap(
    conn: Connection,
    proposal: dict[str, Any],
    *,
    decision: str,
    actor_id: str | None,
    note: str | None,
    curated: set[str] | None,
) -> None:
    if curated is not None:
        raise ReviewError("not_a_curator", 403)
    payload = proposal.get("payload") or {}
    resolves = decision == "approve" and payload.get("gap_kind") == GAP_FIX
    if decision != "reject" and not resolves:
        raise ReviewError("source_gap_needs_promotion", 409)
    improvement_proposals_repo().mark_decided(
        proposal["id"],
        status=STATUS_APPLIED if resolves else STATUS_REJECTED,
        decided_by=actor_id,
        note=note or ("Resolved at source." if resolves else None),
        policy_decision="review",
        payload=proposal.get("payload") or {},
        directive_findings=list(proposal.get("directive_findings") or []),
        conn=conn,
    )


def _decide_skill(
    conn: Connection,
    proposal: dict[str, Any],
    *,
    decision: str,
    actor_id: str | None,
    note: str | None,
    curated: set[str] | None,
    applied: dict[str, Any] | None,
) -> None:
    if curated is not None:
        raise ReviewError("not_a_curator", 403)
    if decision == "approve" and applied is None:
        raise ReviewError("skill_apply_unavailable", 409)
    payload = dict(proposal.get("payload") or {})
    if decision == "approve":
        payload["applied"] = applied
    improvement_proposals_repo().mark_decided(
        proposal["id"],
        status=STATUS_APPLIED if decision == "approve" else STATUS_REJECTED,
        decided_by=actor_id,
        note=note,
        policy_decision="review",
        payload=payload,
        directive_findings=list(proposal.get("directive_findings") or []),
        conn=conn,
    )


def _decide_semantic(
    conn: Connection,
    proposal: dict[str, Any],
    *,
    decision: str,
    actor_id: str | None,
    note: str | None,
    edits: dict[str, Any] | None,
    policy_decision: str,
    curated: set[str] | None,
) -> annotation_review.SemanticOutcome:
    _require_curated(curated, [])
    if policy_decision == "auto":
        raise ReviewError("policy_declined", 409)
    try:
        outcome = annotation_review.decide_locked(
            conn, proposal, decision=decision, actor_id=actor_id, note=note, edits=edits
        )
    except annotation_review.AnnotationReviewError as exc:
        raise ReviewError(exc.code, exc.status) from exc
    improvement_proposals_repo().mark_decided(
        proposal["id"],
        status=STATUS_APPLIED if decision == "approve" else STATUS_REJECTED,
        decided_by=actor_id,
        note=note,
        policy_decision=policy_decision,
        payload=outcome.payload,
        directive_findings=outcome.findings,
        conn=conn,
    )
    return outcome


def auto_apply_verdict(proposal: dict[str, Any]) -> str:
    return decide_policy(
        proposal,
        get_memory_config(),
        manifest_unknown=manifest_blocks_auto(proposal),
        owner=decision_owner(proposal),
        target_scope=_target_scope(proposal),
    )


def auto_apply_if_allowed(proposal_id: str) -> dict | None:
    proposal = improvement_proposals_repo().get(proposal_id, reader=MemoryReader.organisation())
    if proposal is None:
        logger.info("memory auto-apply declined for %s: proposal_not_found", proposal_id)
        return None
    owner = decision_owner(proposal)
    if auto_apply_verdict(proposal) != "auto":
        logger.info("memory auto-apply declined for %s: policy_review", proposal_id)
        return None
    if evidence_withdrawn(proposal_id):
        logger.info("memory auto-apply declined for %s: evidence_withdrawn", proposal_id)
        return None
    if _neighbour_held(proposal_id):
        logger.info("memory auto-apply declined for %s: neighbour_check_unreliable", proposal_id)
        return None
    try:
        result = decide(proposal_id, decision="approve", actor_id=owner, policy_decision="auto")
    except ReviewError as exc:
        logger.info("memory auto-apply declined for %s: %s", proposal_id, exc.code)
        return None
    _audit_policy_apply(proposal_id, result, owner)
    return result


def sweep_verified() -> dict[str, int]:
    from src.corporate_memory.team_pick import pick_team

    from src.corporate_memory.autopilot import autopilot_on

    stats = {"considered": 0, "applied": 0}
    if not may_auto_apply(get_memory_config()) or autopilot_on():
        return stats
    proposals = improvement_proposals_repo()
    reader = MemoryReader.organisation()
    after = _sweep_cursor["after"]
    waiting = proposals.oldest_verified(limit=AUTO_APPLY_SWEEP_SCAN, reader=reader, after=after)
    if not waiting and after is not None:
        waiting = proposals.oldest_verified(limit=AUTO_APPLY_SWEEP_SCAN, reader=reader)
    for position in waiting:
        if stats["applied"] >= AUTO_APPLY_SWEEP_LIMIT:
            break
        _sweep_cursor["after"] = position
        stats["considered"] += 1
        try:
            pick_team(position[1])
            applied = auto_apply_if_allowed(position[1])
        except Exception:
            logger.exception("memory auto-apply sweep: proposal %s failed; it waits for the next pass", position[1])
            continue
        if applied is not None:
            stats["applied"] += 1
    else:
        if len(waiting) < AUTO_APPLY_SWEEP_SCAN:
            _sweep_cursor["after"] = None
    return stats


def evidence_withdrawn(proposal_id: str) -> bool:
    reader = MemoryReader.organisation()
    return proposal_id in improvement_proposals_repo().evidence_withdrawn_at([proposal_id], reader=reader)


def close_evidence_withdrawn(now: datetime | None = None) -> int:
    config = get_memory_config()
    if (config or {}).get("approval_policy") != "auto":
        return 0
    moment = now or datetime.now(UTC)
    waiting = improvement_proposals_repo().open_with_withdrawn_evidence(
        before=moment - EVIDENCE_WITHDRAWN_GRACE, reader=MemoryReader.organisation()
    )
    closed = 0
    for proposal_id in waiting[:AUTO_APPLY_SWEEP_LIMIT]:
        try:
            decide(proposal_id, decision="reject", actor_id=None, note=EVIDENCE_WITHDRAWN_NOTE, policy_decision="auto")
        except ReviewError as exc:
            logger.info("memory evidence-withdrawn close declined for %s: %s", proposal_id, exc.code)
            continue
        _audit_evidence_withdrawn(proposal_id)
        closed += 1
    return closed


def _audit_evidence_withdrawn(proposal_id: str) -> None:
    from src.audit_helpers import log_safe

    log_safe(
        user_id=None,
        action="memory.proposal_decide",
        resource=f"improvement_proposal:{proposal_id}",
        params={"decision": "reject", "decided_as": "policy", "reason": "evidence_withdrawn"},
        result="success",
        client_kind="system",
    )


def close_already_known(proposal_id: str) -> dict | None:
    proposal = improvement_proposals_repo().get(proposal_id, reader=MemoryReader.organisation())
    if proposal is None:
        return None
    latest = memory_checks_repo().latest_evaluation(proposal_id, reader=MemoryReader.organisation())
    if not already_known(proposal, get_memory_config(), latest):
        return None
    evaluation = latest or {}
    note = ALREADY_KNOWN_NOTE if evaluation.get("candidate_rate") is not None else ALREADY_KNOWN_EARLY_NOTE
    try:
        result = decide(proposal_id, decision="reject", actor_id=None, note=note, policy_decision="auto")
    except ReviewError as exc:
        logger.info("memory already-known close declined for %s: %s", proposal_id, exc.code)
        return None
    runs = memory_checks_repo().runs_for_evaluation(evaluation["id"], reader=MemoryReader.organisation())
    _audit_already_known(proposal_id, evaluation, stopped=stopped_early(runs))
    return result


def _audit_already_known(proposal_id: str, evaluation: dict, *, stopped: bool) -> None:
    from src.audit_helpers import log_safe

    log_safe(
        user_id=None,
        action="memory.proposal_decide",
        resource=f"improvement_proposal:{proposal_id}",
        params={
            "decision": "reject",
            "action": "create",
            "decided_as": "policy",
            "reason": "already_known",
            "evaluation_id": evaluation.get("id"),
            "baseline_rate": evaluation.get("baseline_rate"),
            "candidate_rate": evaluation.get("candidate_rate"),
            "stopped_early": stopped,
        },
        result="success",
        client_kind="system",
    )


def _audit_policy_apply(proposal_id: str, result: dict, owner: str | None) -> None:
    from src.audit_helpers import log_safe

    item = result.get("item")
    params: dict[str, Any] = {
        "decision": "approve",
        "action": (result.get("proposal") or {}).get("action"),
        "item_id": item["id"] if item else None,
        "decided_as": "policy",
    }
    if owner is not None:
        params["resolving_author"] = owner
    log_safe(
        user_id=None,
        action="memory.proposal_decide",
        resource=f"improvement_proposal:{proposal_id}",
        params=params,
        result="success",
        client_kind="system",
    )


def retire_item(
    item_id: str,
    *,
    curated: set[str] | None = None,
    actor_id: str | None = None,
    note: str | None = None,
    expected_revision: int | None = None,
) -> dict:
    items = memory_items_repo()
    with items.transaction() as conn:
        statuses = items.lock_items([item_id], conn=conn)
        if item_id not in statuses:
            raise ReviewError("item_not_found", 404)
        _require_curated(
            curated, items.domain_ids_for([item_id], conn=conn, reader=MemoryReader.organisation()).get(item_id, [])
        )
        if expected_revision is not None:
            current = items.get(item_id, conn=conn, reader=MemoryReader.organisation()) or {}
            if int(current.get("revision") or 0) != expected_revision:
                raise ReviewError("item_changed", 409)
        if not items.retire(item_id, by=actor_id, note=note, conn=conn):
            raise ReviewError("target_not_active", 409)
        retired = items.get(item_id, conn=conn, reader=MemoryReader.organisation())
    _forget_graph_records([item_id])
    return retired


def _curator_may_close(proposal: dict[str, Any], curated: Collection[str] | None) -> bool:
    if curated is None:
        return True
    payload = proposal.get("payload") or {}
    domains = set(payload.get("domain_ids") or [])
    return payload.get("admin_only") is not True and bool(domains) and domains <= set(curated)


def settled_by_retiring(proposal: dict[str, Any], item_id: str, curated: Collection[str] | None = None) -> str | None:
    if proposal.get("target_id") != item_id or not _curator_may_close(proposal, curated):
        return None
    if proposal["action"] == "retire":
        return "approve"
    if unrevised_recheck(proposal):
        return "reject"
    return None


def close_retire_proposals(item_id: str, *, actor_id: str | None, curated: set[str] | None = None) -> list[str]:
    settled = [
        (proposal["id"], decision)
        for proposal in improvement_proposals_repo().open_for_item(item_id, reader=MemoryReader.organisation())
        if (decision := settled_by_retiring(proposal, item_id, curated)) is not None
    ]
    closed: list[str] = []
    for proposal_id, decision in settled:
        try:
            decide(proposal_id, decision=decision, actor_id=actor_id, note=RETIRED_DIRECTLY_NOTE, curated=curated)
        except ReviewError as exc:
            logger.info("proposal %s left open after retiring %s: %s", proposal_id, item_id, exc.code)
            continue
        closed.append(proposal_id)
    return closed
