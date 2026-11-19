from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

from src.company_decisions import memory_conflicts, notify, request_notify, service
from src.company_decisions.contradictions import propose_retirements, qualifying_items
from src.company_decisions.errors import DecisionError
from src.company_decisions.request_links import announce_to_askers, question_upsert
from src.company_decisions.rights import owned_domain_ids, owns, reaches
from src.company_decisions.routing import owners_for
from src.repositories import company_decisions_repo, decision_requests_repo, memory_domains_repo
from src.repositories.company_decisions_pg import ACTIVE, PENDING
from src.repositories.decision_requests_pg import (
    DECLINED,
    DRAFT,
    OPEN,
    ORIGIN_AGENT,
    ORIGIN_DECISION_REVIEW,
    ORIGIN_MEMORY_CONFLICT,
    ORIGIN_OPEN_QUESTION,
    ORIGIN_PERSON,
    STATUSES,
    WITHDRAWN,
    RequestStateError,
    new_request_id,
)

MAX_READINGS = 5
PASS_REASON_MAX = 280
OUTCOME_CREATED = "created"
OUTCOME_VOTED = "voted"
OUTCOME_ALREADY_VOTED = "already_voted"
OUTCOME_DRAFTED = "drafted"


@dataclass(frozen=True)
class Caller:
    user: Any
    person_id: str | None
    person_credential: bool
    owned: set[str] | None
    via: str
    audience: Any = None

    def reaches(self, domain_id: str | None) -> bool:
        return self.audience is not None and reaches(self.audience, domain_id)

    @property
    def admin(self) -> bool:
        return self.person_credential and self.owned is None


def caller_for(user: Any, *, person_credential: bool, via: str) -> Caller:
    from src.audit_helpers import identity_for_audit
    from src.corporate_memory.delivery import audience_for

    person, _email = identity_for_audit(user)
    owned = owned_domain_ids(user) if person_credential else set()
    return Caller(
        user=user,
        person_id=person,
        person_credential=person_credential,
        owned=owned,
        via=via,
        audience=audience_for(user),
    )


def _state(fn: Any, *args: Any, **kwargs: Any) -> Any:
    try:
        return fn(*args, **kwargs)
    except RequestStateError as exc:
        raise DecisionError(exc.code, 404 if exc.code.endswith("not_found") else 409) from exc


def _voters(request_id: str) -> set[str]:
    return set(decision_requests_repo().voters(request_id))


def _own_request(caller: Caller, request: dict[str, Any]) -> bool:
    if caller.person_id is None or caller.person_id != request["requested_by"]:
        return False
    return caller.person_credential or caller.reaches(request["domain_id"])


def can_see(caller: Caller, request: dict[str, Any], voters: set[str] | None = None) -> bool:
    if request["status"] == DRAFT or _own_request(caller, request):
        return _own_request(caller, request)
    if caller.person_credential and owns(caller.owned, request["domain_id"]):
        return True
    if caller.person_id is None or not caller.reaches(request["domain_id"]):
        return False
    return caller.person_id in (voters if voters is not None else _voters(request["id"]))


def redacted(request: dict[str, Any]) -> dict[str, Any]:
    return {**request, "context": None, "readings": [], "origin_ref": None, "passed_by": None}


def can_decide(caller: Caller, request: dict[str, Any]) -> bool:
    return caller.person_credential and request["status"] == OPEN and owns(caller.owned, request["domain_id"])


def get_request(caller: Caller, request_id: str) -> dict[str, Any]:
    row = decision_requests_repo().get(request_id)
    if row is None or not can_see(caller, row):
        raise DecisionError("request_not_found", 404)
    return row


def list_requests(
    caller: Caller,
    *,
    scope: str,
    status: str | None,
    domain_id: str | None,
    q: str | None,
    limit: int,
    offset: int,
) -> tuple[list[dict[str, Any]], bool]:
    if scope == "all" and not caller.admin:
        raise DecisionError("admin_required", 403)
    if scope == "routed" and not caller.person_credential:
        return [], False
    if status == "all":
        statuses = list(STATUSES)
    elif status:
        statuses = [status]
    else:
        statuses = [OPEN, DRAFT] if scope == "mine" else [OPEN]
    rows = decision_requests_repo().list_for(
        scope=scope,
        user_id=caller.person_id,
        owned_domain_ids=caller.owned,
        statuses=statuses,
        domain_id=domain_id,
        q=q,
        limit=limit + 1,
        offset=offset,
        reach_domain_ids=frozenset() if caller.audience is None else caller.audience.domain_ids,
        reach_domainless=caller.audience is not None and not caller.audience.restricted,
        requester_unrestricted=caller.person_credential,
        passed_first=_owners_on(),
    )
    return rows[:limit], len(rows) > limit


def _owners_on() -> bool:
    from src.corporate_memory.question_routing import owners_on

    return owners_on()


def _check_rate(person: str) -> None:
    from app.instance_config import get_company_decisions_request_file_per_minute

    per_minute = get_company_decisions_request_file_per_minute()
    try:
        from app.coordination.factory import coordination

        used = coordination().incr(f"decision-request-file:{person}:{int(time.time() // 60)}", ttl_s=120)
    except Exception:  # noqa: BLE001
        return
    if used > per_minute:
        raise DecisionError("rate_limited", 429)


def _domain(domain_id: str | None) -> str | None:
    if domain_id is not None and memory_domains_repo().get(domain_id) is None:
        raise DecisionError("unknown_domain", 422)
    return domain_id


def _origin(caller: Caller, payload: dict[str, Any]) -> tuple[str, str | None, str, str | None]:
    question_id = payload.get("open_question_id")
    review_id = payload.get("review_decision_id")
    if question_id and review_id:
        raise DecisionError("one_origin_only", 422)
    if question_id:
        if not caller.admin:
            raise DecisionError("admin_required", 403)
        from src.corporate_memory.open_questions import OpenQuestionError, find_open_question

        try:
            question = find_open_question(question_id)
        except OpenQuestionError as exc:
            raise DecisionError(exc.code, exc.status) from exc
        return question.subject, question.question_key, ORIGIN_OPEN_QUESTION, question.question_id
    text = " ".join(str(payload.get("question") or "").split())
    if not text:
        raise DecisionError("empty_question", 422)
    if review_id:
        reviewed = service.get_decision(caller.user, review_id, person_credential=caller.person_credential)
        return text, None, ORIGIN_DECISION_REVIEW, reviewed["id"]
    return text, None, ORIGIN_PERSON if caller.person_credential else ORIGIN_AGENT, None


def file_request(caller: Caller, payload: dict[str, Any]) -> tuple[dict[str, Any], str]:
    if caller.person_id is None:
        raise DecisionError("person_required", 403)
    _check_rate(caller.person_id)
    question, key, origin, origin_ref = _origin(caller, payload)
    readings = list(payload.get("readings") or [])
    if len(readings) > MAX_READINGS:
        raise DecisionError("too_many_readings", 422)
    row = {
        "id": new_request_id(),
        "question": question[:500],
        "question_key": key if key is not None else decision_requests_repo().question_key(question),
        "context": payload.get("context"),
        "readings": readings,
        "domain_id": _domain(payload.get("domain_id")),
        "origin": origin,
        "origin_ref": origin_ref,
        "requested_by": caller.person_id,
        "requested_via": caller.via,
    }
    repo = decision_requests_repo()
    if not caller.person_credential:
        drafted = repo.insert_draft(row)
        request_notify.draft(drafted)
        return drafted, OUTCOME_DRAFTED
    filed, created, voted = _state(repo.file_open, row)
    if created:
        request_notify.routed(filed, owners_for(filed["domain_id"]).user_ids, caller.person_id)
        return filed, OUTCOME_CREATED
    return filed, OUTCOME_VOTED if voted else OUTCOME_ALREADY_VOTED


def pass_question_on(caller: Caller, question_id: str, domain_id: str, reason: str) -> tuple[dict[str, Any], str]:
    from src.corporate_memory.open_questions import OpenQuestionError, find_open_question

    if caller.person_id is None or not caller.person_credential:
        raise DecisionError("person_required", 403)
    text = " ".join(str(reason or "").split())
    if not text:
        raise DecisionError("reason_required", 422)
    if len(text) > PASS_REASON_MAX:
        raise DecisionError("reason_too_long", 422)
    try:
        question = find_open_question(question_id)
    except OpenQuestionError as exc:
        raise DecisionError(exc.code, exc.status) from exc
    row: dict[str, Any] = {
        "id": new_request_id(),
        "question": question.subject[:500],
        "question_key": question.question_key,
        "context": text,
        "readings": [],
        "domain_id": _domain(domain_id),
        "origin": ORIGIN_OPEN_QUESTION,
        "origin_ref": question.question_id,
        "requested_by": caller.person_id,
        "requested_via": caller.via,
    }
    repo = decision_requests_repo()
    existing = repo.find_open_for_key(question.question_key)
    if existing is not None and existing["domain_id"] not in (None, domain_id):
        raise DecisionError("request_routed_elsewhere", 409)
    filed, created, voted = _state(repo.file_open, row)
    moved = False
    if not created:
        if filed["domain_id"] is None:
            filed = _state(repo.move, filed["id"], domain_id)
            moved = True
        elif filed["domain_id"] != domain_id:
            raise DecisionError("request_routed_elsewhere", 409)
        if text not in str(filed.get("context") or ""):
            context = f"{filed['context']}\n\n{text}" if filed.get("context") else text
            filed = _state(repo.update_text, filed["id"], {"context": context[:4000]})
    passed = _state(repo.mark_passed, filed["id"], caller.person_id)
    if created or moved:
        request_notify.routed(passed, owners_for(passed["domain_id"]).user_ids, caller.person_id)
    if created:
        return passed, OUTCOME_CREATED
    return passed, OUTCOME_VOTED if voted else OUTCOME_ALREADY_VOTED


def confirm_request(caller: Caller, request_id: str) -> tuple[dict[str, Any], str]:
    draft = get_request(caller, request_id)
    if draft["status"] != DRAFT:
        raise DecisionError("not_a_draft", 409)
    opened, folded, voted = _state(decision_requests_repo().confirm_draft, request_id, caller.person_id, caller.via)
    request_notify.draft_settled(draft, "Confirmed")
    if folded:
        return opened, OUTCOME_VOTED if voted else OUTCOME_ALREADY_VOTED
    request_notify.routed(opened, owners_for(opened["domain_id"]).user_ids, caller.person_id)
    return opened, OUTCOME_CREATED


def discard_draft(caller: Caller, request_id: str) -> dict[str, Any]:
    draft = get_request(caller, request_id)
    if draft["status"] != DRAFT:
        raise DecisionError("not_a_draft", 409)
    decision_requests_repo().delete_draft(request_id)
    request_notify.draft_settled(draft, "Discarded")
    return draft


def vote_request(caller: Caller, request_id: str) -> tuple[dict[str, Any], bool]:
    get_request(caller, request_id)
    return _state(decision_requests_repo().vote, request_id, caller.person_id, caller.via)


def update_request(caller: Caller, request_id: str, fields: dict[str, Any]) -> dict[str, Any]:
    request = get_request(caller, request_id)
    repo = decision_requests_repo()
    text = {k: v for k, v in fields.items() if k in ("context", "readings")}
    if text:
        if caller.person_id != request["requested_by"]:
            raise DecisionError("not_the_requester", 403)
        if len(text.get("readings") or []) > MAX_READINGS:
            raise DecisionError("too_many_readings", 422)
        request = _state(repo.update_text, request_id, text)
    if "domain_id" in fields and fields["domain_id"] != request["domain_id"]:
        if request["origin"] == ORIGIN_MEMORY_CONFLICT:
            raise DecisionError("memory_conflict_not_movable", 409)
        target = _domain(fields["domain_id"])
        if not (owns(caller.owned, request["domain_id"]) and owns(caller.owned, target)):
            raise DecisionError("decision_rights_required", 403)
        request = _state(repo.move, request_id, target)
        request_notify.routed(request, owners_for(target).user_ids, caller.person_id)
    return request


def _source_refs(request: dict[str, Any], payload: dict[str, Any]) -> list[dict[str, str]]:
    refs = [{"type": r["type"], "id": r["id"]} for r in payload.get("source_refs") or []]
    refs.append({"type": "decision_request", "id": request["id"]})
    if request["origin"] == ORIGIN_OPEN_QUESTION and request["origin_ref"]:
        refs.append({"type": "open_question", "id": request["origin_ref"]})
    unique = list({(r["type"], r["id"]): r for r in refs}.values())
    if len(unique) > 20:
        raise DecisionError("too_many_source_refs", 422)
    return unique


def _closing_hook(request: dict[str, Any], choice: str | None, caller: Caller, decided_by: str | None) -> Any:
    if choice is None:
        return question_upsert(request["question_key"], decided_by)
    return memory_conflicts.resolver(request, choice, caller.person_id, caller.owned)


def decide_request(caller: Caller, request_id: str, payload: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    request = get_request(caller, request_id)
    if not can_decide(caller, request):
        raise DecisionError("decision_rights_required" if request["status"] == OPEN else "not_open", 403)
    repo = decision_requests_repo()
    choice = payload.get("memory_conflict_choice")
    memory_conflicts.check_choice(request, choice)
    link_id = payload.get("link_decision_id")
    if link_id and choice is not None:
        raise DecisionError("memory_conflict_needs_new_decision", 422)
    if link_id:
        linked = company_decisions_repo().get(link_id)
        if linked is None or not service.can_see_row(caller.user, linked, person_credential=True):
            raise DecisionError("decision_not_found", 404)
        if linked["status"] != ACTIVE:
            raise DecisionError("decision_not_active", 409)
        if not owns(caller.owned, linked["domain_id"]):
            raise DecisionError("decision_rights_required", 403)
        upsert = _closing_hook(request, choice, caller, linked["decided_by_user_id"])
        closed, decision = _state(
            repo.decide,
            request_id,
            decision_row=None,
            link_decision_id=link_id,
            actor_id=caller.person_id,
            upsert_question=upsert,
        )
        notify.linked(decision, closed, caller.person_id, owners_for(decision["domain_id"]).user_ids)
        request_notify.resolved(closed, decision, caller.person_id)
        announce_to_askers(closed, decision, caller.person_id)
        return closed, decision
    if choice is not None:
        payload = memory_conflicts.decision_payload(request, choice, payload)
    record_payload = {
        **payload,
        "domain_id": request["domain_id"],
        "source_refs": _source_refs(request, payload),
    }
    row, _predecessor = service.prepare_record(caller.user, record_payload)
    contradicted = qualifying_items(caller.user, row["domain_id"], payload.get("contradicted_item_ids") or [])
    row = {**row, "request_id": request_id, "question_key": request["question_key"]}
    if choice is not None and row["status"] == PENDING:
        raise DecisionError("memory_conflict_decided_by_self", 422)
    upsert = _closing_hook(request, choice, caller, row["decided_by_user_id"])
    updated, decision = _state(
        repo.decide,
        request_id,
        decision_row=row,
        link_decision_id=None,
        actor_id=caller.person_id,
        upsert_question=upsert,
    )
    if decision["status"] == PENDING:
        notify.confirmation_requested(decision)
        return updated, decision
    propose_retirements(decision, contradicted, caller.person_id)
    request_notify.resolved(updated, decision, caller.person_id)
    announce_to_askers(updated, decision, caller.person_id)
    return updated, decision


def decline_request(caller: Caller, request_id: str, note: str) -> dict[str, Any]:
    request = get_request(caller, request_id)
    if not can_decide(caller, request):
        raise DecisionError("decision_rights_required" if request["status"] == OPEN else "not_open", 403)
    closed = _state(decision_requests_repo().close, request_id, status=DECLINED, actor_id=caller.person_id, note=note)
    request_notify.resolved(closed, None, caller.person_id)
    return closed


def withdraw_request(caller: Caller, request_id: str, note: str) -> dict[str, Any]:
    request = get_request(caller, request_id)
    if caller.person_id != request["requested_by"] and not caller.admin:
        raise DecisionError("not_the_requester", 403)
    closed = _state(decision_requests_repo().close, request_id, status=WITHDRAWN, actor_id=caller.person_id, note=note)
    request_notify.resolved(closed, None, caller.person_id)
    return closed


def unowned(domain_id: str | None) -> bool:
    return owners_for(domain_id).unowned
