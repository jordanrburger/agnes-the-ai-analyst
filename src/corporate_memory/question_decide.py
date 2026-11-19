from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, cast

from connectors.llm.base import StructuredExtractor
from src.corporate_memory.open_questions import (
    QUESTION_OPEN,
    OpenQuestion,
    OpenQuestionError,
    answer_open_question,
    close_group,
    find_open_question,
    group_for_key,
)
from src.observability.llm_context import llm_context
from src.repositories import memory_open_questions_repo
from src.repositories.memory_open_questions_pg import QUESTION_ANSWERED, QUESTION_DECIDED

logger = logging.getLogger(__name__)

SWITCH = "memory_question_decide"
Target = Literal["memory", "decision", "metric"]
TARGET_MEMORY: Target = "memory"
TARGET_DECISION: Target = "decision"
TARGET_METRIC: Target = "metric"
TARGETS: tuple[Target, ...] = (TARGET_MEMORY, TARGET_DECISION, TARGET_METRIC)
DraftFailure = Literal["no_model", "model_failed", "nothing_drafted"]
NOTICE_KIND = "open_question_resolved"
DRAFT_TIMEOUT_S = 30.0
MAX_DRAFT_TOKENS = 600
MAX_ANSWER_CHARS = 2000
MAX_TITLE_CHARS = 200
DRAFT_SCHEMA_NAME = "open_question_draft"
DRAFT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["answer", "destination", "reason"],
    "properties": {
        "answer": {"type": "string"},
        "destination": {"type": "string", "enum": list(TARGETS)},
        "reason": {"type": "string"},
    },
}
_DRAFT_SYSTEM = (
    "You draft an answer to a question that several people in one company asked their AI assistant and it could "
    "not answer. A person with the right to decide will read, edit and approve your draft, so write what they "
    "would sign: one to four plain sentences, stated as the company's position, with no greeting. Never invent a "
    "fact, number, name or date. Where the answer depends on something you cannot know, write a placeholder in "
    "square brackets such as [threshold] for the decider to fill. Then pick where the approved answer belongs: "
    "'decision' when it is a business call someone must make, a rule or a policy (whether something counts, who "
    "approves, what is allowed); 'metric' when it says how a number or metric is defined or calculated; 'memory' "
    "when it is a fact or a how-to the assistant should simply know. Give the reason for the destination in one "
    "short sentence."
)


def decisions_on() -> bool:
    from app.instance_config import get_company_decisions_enabled

    return bool(get_company_decisions_enabled())


def decide_on() -> bool:
    from app.switches import switch_value

    return bool(switch_value("corporate_memory_v2")) and bool(switch_value(SWITCH))


@dataclass(frozen=True)
class Asker:
    user_id: str
    times: int
    first_asked_at: datetime
    last_asked_at: datetime


@dataclass(frozen=True)
class Askers:
    named: list[Asker]
    others: int


def _seen_by(reach: frozenset[str] | None, viewer_groups: set[str]) -> bool:
    return reach is None or bool(reach & viewer_groups)


def askers(question: OpenQuestion, viewer_id: str, directory: Any = None) -> Askers:
    from src.corporate_memory.question_asks import _directory, signal_reach

    directory = directory if directory is not None else _directory()
    viewer_groups = set(directory.group_ids_of(viewer_id))
    by_user: dict[str, list[Any]] = {}
    for ask in question.asks:
        if ask.user_id:
            by_user.setdefault(ask.user_id, []).append(ask)
    named: list[Asker] = []
    for user_id, asks in by_user.items():
        if user_id != viewer_id and not all(
            _seen_by(signal_reach(ask.audience_hint, user_id, directory), viewer_groups) for ask in asks
        ):
            continue
        times = [ask.asked_at for ask in asks]
        named.append(Asker(user_id, len(asks), min(times), max(times)))
    named.sort(key=lambda a: (-a.times, -a.last_asked_at.timestamp(), a.user_id))
    return Askers(named=named, others=len(by_user) - len(named))


@dataclass(frozen=True)
class Draft:
    answer: str | None
    destination: Target | None
    reason: str | None
    failure: DraftFailure | None = None


def _draft_prompt(question: OpenQuestion, domain_name: str | None) -> str:
    lines = ["The question, as people worded it:"]
    lines += [f"- {wording.subject}" for wording in question.wordings] or [f"- {question.subject}"]
    topics = [str(topic["topic_name"]) for topic in question.topics if topic.get("topic_name")]
    if topics:
        lines.append(f"Conversation topics it came up in: {', '.join(topics[:5])}.")
    if domain_name:
        lines.append(f"Business area: {domain_name}.")
    lines.append(
        f"{question.distinct_users} people asked it in {question.conversations} conversations. Draft the answer "
        "and pick its destination."
    )
    return "\n".join(lines)


def _draft_extractor() -> StructuredExtractor | None:
    from src.corporate_memory.llm_client import build_memory_extractor

    try:
        return build_memory_extractor()
    except Exception:
        logger.warning("open question draft: no model", exc_info=True)
        return None


def draft_answer(
    question: OpenQuestion,
    *,
    domain_name: str | None = None,
    user_id: str | None = None,
    extractor: StructuredExtractor | None = None,
) -> Draft:
    if question.status != QUESTION_OPEN:
        raise OpenQuestionError("question_decided", 409)
    model = extractor if extractor is not None else _draft_extractor()
    if model is None:
        return Draft(None, None, None, "no_model")
    try:
        with llm_context(
            workload="corporate_memory",
            purpose="open_question_draft",
            user_id=user_id,
            subject_id=f"open_question/{question.question_id}",
        ):
            payload = model.extract_json(
                prompt=_draft_prompt(question, domain_name),
                max_tokens=MAX_DRAFT_TOKENS,
                json_schema=DRAFT_SCHEMA,
                schema_name=DRAFT_SCHEMA_NAME,
                system=_DRAFT_SYSTEM,
                timeout_s=DRAFT_TIMEOUT_S,
            )
    except Exception:
        logger.warning("open question draft failed for %s", question.question_id, exc_info=True)
        return Draft(None, None, None, "model_failed")
    if not isinstance(payload, dict):
        return Draft(None, None, None, "model_failed")
    answer = " ".join(str(payload.get("answer") or "").split())[:MAX_ANSWER_CHARS]
    if not answer:
        return Draft(None, None, None, "nothing_drafted")
    destination = payload.get("destination")
    reason = " ".join(str(payload.get("reason") or "").split()) or None
    return Draft(answer, cast(Target, destination) if destination in TARGETS else None, reason)


@dataclass(frozen=True)
class Resolution:
    question: OpenQuestion
    target: Target
    decision_id: str | None = None
    proposal_id: str | None = None
    notified: int = 0


def _locked(question_id: str, work: Callable[[OpenQuestion], Resolution]) -> Resolution:
    head = find_open_question(question_id)
    with memory_open_questions_repo().question_lock(head.question_id) as held:
        if not held:
            raise OpenQuestionError("question_decided", 409)
        question = find_open_question(question_id)
        if question.status != QUESTION_OPEN:
            raise OpenQuestionError("question_decided", 409)
        return work(question)


def _record_decision(user: Mapping[str, Any], text: str, title: str | None) -> Callable[[OpenQuestion], Resolution]:
    def work(question: OpenQuestion) -> Resolution:
        if not decisions_on():
            raise OpenQuestionError("decisions_unavailable", 409)
        from src.company_decisions.errors import DecisionError
        from src.company_decisions.rights import person_id
        from src.company_decisions.service import prepare_record
        from src.repositories import company_decisions_repo
        from src.repositories.company_decisions_pg import ACTIVE

        payload = {
            "title": (title or question.subject).strip()[:MAX_TITLE_CHARS],
            "statement": text,
            "domain_id": question.domain_id,
            "source_refs": [{"type": "open_question", "id": question.question_id}],
        }
        try:
            row, _ = prepare_record(user, payload)
        except DecisionError as exc:
            raise OpenQuestionError(exc.code, exc.status) from exc
        if row["status"] != ACTIVE:
            raise OpenQuestionError("decision_rights_required", 403)
        actor = person_id(user)

        def close(conn: Any, created: dict[str, Any]) -> None:
            close_group(
                question,
                status=QUESTION_DECIDED,
                actor_id=actor,
                note=None,
                answer_signal_id=None,
                decision_id=created["id"],
                conn=conn,
            )

        created = company_decisions_repo().insert(row, then=close)
        return Resolution(find_open_question(question.question_id), TARGET_DECISION, decision_id=created["id"])

    return work


def _propose_metric_note(actor_id: str, text: str, metric_address: str) -> Callable[[OpenQuestion], Resolution]:
    def work(question: OpenQuestion) -> Resolution:
        from src.corporate_memory.open_questions import _close
        from src.semantic.annotation_review import AnnotationReviewError, submit_finding

        try:
            created = submit_finding(
                actor_id=actor_id,
                address=metric_address,
                action="create",
                op="append_caveat",
                new_text=text,
                statement=text,
                annotation_id=None,
                supersedes_memory_item_ids=[],
            )
        except AnnotationReviewError as exc:
            raise OpenQuestionError(exc.code, exc.status) from exc
        closed = _close(
            question,
            status=QUESTION_ANSWERED,
            actor_id=actor_id,
            note=f"semantic proposal {created['id']}",
            answer_signal_id=None,
        )
        return Resolution(closed, TARGET_METRIC, proposal_id=created["id"])

    return work


def resolve(
    question_id: str,
    *,
    user: Mapping[str, Any],
    target: str,
    text: str,
    title: str | None = None,
    metric_address: str | None = None,
) -> Resolution:
    text = " ".join((text or "").split())
    if not text:
        raise OpenQuestionError("empty_answer", 422)
    if len(text) > MAX_ANSWER_CHARS:
        raise OpenQuestionError("answer_too_long", 422)
    actor_id = str(user["id"])
    if target == TARGET_MEMORY:
        resolution = Resolution(answer_open_question(question_id, answer=text, actor_id=actor_id), TARGET_MEMORY)
    elif target == TARGET_DECISION:
        resolution = _locked(question_id, _record_decision(user, text, title))
    elif target == TARGET_METRIC:
        address = (metric_address or "").strip()
        if not address:
            raise OpenQuestionError("metric_address_required", 422)
        if "/" not in address.rpartition("#")[2]:
            address = f"{address}/ai_context"
        resolution = _locked(question_id, _propose_metric_note(actor_id, text, address))
    else:
        raise OpenQuestionError("unknown_target", 422)
    if resolution.target == TARGET_MEMORY:
        return resolution
    notified = announce(
        resolution.question,
        actor_id=actor_id,
        target=resolution.target,
        text=text,
        decision_id=resolution.decision_id,
    )
    return Resolution(resolution.question, resolution.target, resolution.decision_id, resolution.proposal_id, notified)


_HEADLINES: dict[str, str] = {
    TARGET_MEMORY: "Answered",
    TARGET_DECISION: "Decided",
    TARGET_METRIC: "Answered",
}


def _latest_wording(question: OpenQuestion) -> dict[str, str]:
    subjects = {wording.question_key: wording.subject for wording in question.wordings}
    latest: dict[str, tuple[datetime, str]] = {}
    for ask in question.asks:
        if ask.user_id and (ask.user_id not in latest or ask.asked_at > latest[ask.user_id][0]):
            latest[ask.user_id] = (ask.asked_at, ask.question_key)
    return {user_id: subjects.get(key, question.subject) for user_id, (_, key) in latest.items()}


def _item_reaches(audience: Any, item: Mapping[str, Any]) -> bool:
    domains = [str(d) for d in item.get("domain_ids") or []]
    if not domains:
        return not audience.restricted
    return audience.domain_ids is None or any(d in audience.domain_ids for d in domains)


def _reachable(
    user_ids: Iterable[str],
    question: OpenQuestion,
    decision: dict[str, Any] | None,
    item: Mapping[str, Any] | None = None,
) -> list[str]:
    from src.corporate_memory.delivery import audience_for
    from src.repositories import users_repo

    kept: list[str] = []
    for user_id in sorted(user_ids):
        user = users_repo().get_by_id(user_id)
        if user is None or not user.get("active", True):
            continue
        audience = audience_for(dict(user))
        if question.domain_id is not None:
            if audience.domain_ids is not None and question.domain_id not in audience.domain_ids:
                continue
        if item is not None and not _item_reaches(audience, item):
            continue
        if item is not None:
            from src.corporate_memory.delivery import sharepoint_readable

            if not sharepoint_readable(audience, [dict(item)]):
                continue
        if decision is not None:
            from src.company_decisions.service import can_see_row

            if not can_see_row(user, decision, person_credential=True):
                continue
        kept.append(user_id)
    return kept


def announce(
    question: OpenQuestion,
    *,
    actor_id: str | None,
    target: str,
    text: str | None,
    decision_id: str | None = None,
    already_told: Iterable[str] = (),
    item: Mapping[str, Any] | None = None,
    event: str | None = None,
) -> int:
    if not decide_on():
        return 0
    try:
        from app.notifications import publish_notification
        from src.repositories import company_decisions_repo

        decision = company_decisions_repo().get(decision_id) if decision_id else None
        wordings = _latest_wording(question)
        recipients = _reachable(set(wordings) - {actor_id} - set(already_told), question, decision, item)
        headline = _HEADLINES.get(target, "Answered")
        body = str((decision or {}).get("statement") or text or "")
        stamp = question.decided_at.isoformat() if question.decided_at else ""
        for user_id in recipients:
            publish_notification(
                user_id,
                {
                    "kind": NOTICE_KIND,
                    "title": f"{headline}: {wordings[user_id]}"[:200],
                    "body": body[:500],
                    "event_key": f"open_question:{question.question_id}:resolved:{event or stamp}"[:200],
                    "url": f"/decisions/{decision_id}" if decision_id else None,
                    "target_type": "open_question",
                    "target_id": question.question_id,
                },
            )
        return len(recipients)
    except Exception:
        logger.warning("open question announcement dropped for %s", question.question_id, exc_info=True)
        return 0


def announce_request_decision(
    question_key: str, decision: Mapping[str, Any], actor_id: str | None, *, already_told: Iterable[str] = ()
) -> int:
    if not decide_on():
        return 0
    question = group_for_key(question_key)
    if question is None or question.status != QUESTION_DECIDED or question.decision_id != decision.get("id"):
        return 0
    return announce(
        question,
        actor_id=actor_id,
        target=TARGET_DECISION,
        text=None,
        decision_id=str(decision["id"]),
        already_told=already_told,
    )


def announce_applied_answer(proposal_id: str, item: Mapping[str, Any], actor_id: str | None) -> int:
    if not decide_on():
        return 0
    try:
        from src.corporate_memory.scope import MemoryReader
        from src.repositories import improvement_proposals_repo, memory_signals_repo
        from src.repositories.improvement_proposals_pg import normalise_statement
        from src.repositories.memory_signals_pg import ORIGIN_OPEN_QUESTION

        if str(item.get("scope") or "all") != "all":
            return 0
        proposal = improvement_proposals_repo().get(proposal_id, reader=MemoryReader.organisation()) or {}
        evidence = proposal.get("evidence") or []
        told = 0
        for row in evidence:
            if row.get("source") != ORIGIN_OPEN_QUESTION or not row.get("thread_id"):
                continue
            try:
                question = find_open_question(str(row["thread_id"]))
            except OpenQuestionError:
                continue
            if question.status != QUESTION_ANSWERED or not question.answer_signal_id:
                continue
            current = memory_signals_repo().statement_of(question.answer_signal_id, reader=MemoryReader.organisation())
            if current is None or normalise_statement(current) != normalise_statement(row.get("statement")):
                continue
            told += announce(
                question,
                actor_id=actor_id,
                target=TARGET_MEMORY,
                text=str(item.get("statement") or ""),
                already_told=[str(row["user_id"])] if row.get("user_id") else (),
                item=item,
                event=f"applied:{proposal_id}",
            )
        return told
    except Exception:
        logger.warning("announcing the applied answer of %s failed", proposal_id, exc_info=True)
        return 0
