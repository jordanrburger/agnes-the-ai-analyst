from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any

from src.corporate_memory.curator_routing import is_question
from src.corporate_memory.open_questions import (
    QUESTION_OPEN,
    OpenQuestion,
    OpenQuestionError,
    find_open_question,
    merge_open_questions,
    routed_open_groups,
)
from src.corporate_memory.question_asks import (
    INBOX,
    answer_ask,
    decline_ask,
    dismiss_ask,
    eligible_for,
    meant_for_ids,
    still_meant_for,
)
from src.corporate_memory.question_routing import (
    Candidate,
    MetricRef,
    asks_on,
    candidates,
    metric_owners_for,
    metric_ref,
    owners_on,
    teachers_for,
)
from src.repositories import memory_question_asks_repo

logger = logging.getLogger(__name__)

KIND = "memory_question_ask"
TARGET_TYPE = "memory_question_ask"
EVENT_PREFIX = "memory-question-ask:"
ASK_TTL = timedelta(days=7)
LOOKALIKES_SHOWN = 6
OUTCOME_EXPIRED = "expired"
OUTCOME_ANSWERED = "answered"
OUTCOME_DISMISSED = "dismissed"
OUTCOME_ESCALATED = "escalated"
PASSED_TO_OWNERS = "You asked the Decision Owners"
SAME_PERSON = {
    OUTCOME_ANSWERED: "You answered this with a question like it",
    OUTCOME_DISMISSED: "You dismissed this with a question like it",
}
OTHER_PERSON = {
    OUTCOME_ANSWERED: "Someone else answered this question",
    OUTCOME_DISMISSED: "Someone else dismissed this question",
}
JOB_KIND = "memory-question-asks"


@dataclass
class RoutingContext:
    metrics: list[MetricRef]
    teachers_by_topic: dict[str, list[str]]
    curators_by_domain: dict[str, list[str]]
    admins: list[str]
    groups: list[OpenQuestion]
    curator_passes: dict[str, set[str]] = field(default_factory=dict)
    users: dict[str, dict[str, Any] | None] = field(default_factory=dict)
    eligible: dict[str, frozenset[str]] = field(default_factory=dict)
    decision_owners_by_domain: dict[str, list[str]] | None = None

    def suggestion_dropped(self, question: OpenQuestion) -> bool:
        domain_id = question.suggested_domain_id
        if question.domain_id or not domain_id:
            return False
        passed = set().union(*(self.curator_passes.get(key, set()) for key in question.member_keys))
        return bool(passed & set(self.curators_by_domain.get(domain_id, [])))

    def domain_for(self, question: OpenQuestion) -> str | None:
        if question.domain_id:
            return question.domain_id
        if question.suggested_domain_confident and not self.suggestion_dropped(question):
            return question.suggested_domain_id
        return None

    def candidates(self, question: OpenQuestion) -> list[Candidate]:
        domain_id = self.domain_for(question)
        return candidates(
            metric_owners=metric_owners_for([w.subject for w in question.wordings], self.metrics),
            teachers=teachers_for([str(t["topic_id"]) for t in question.topics], self.teachers_by_topic),
            curators=self.curators_by_domain.get(domain_id, []) if domain_id else [],
            admins=self.admins,
            askers=question.asker_ids,
            decision_owners=(
                None
                if self.decision_owners_by_domain is None
                else self.decision_owners_by_domain.get(domain_id, [])
                if domain_id
                else []
            ),
        )

    def user(self, user_id: str) -> dict[str, Any] | None:
        if user_id not in self.users:
            from src.repositories import users_repo

            found = users_repo().get_by_id(user_id)
            self.users[user_id] = found if found and found.get("active", True) is not False else None
        return self.users[user_id]

    def may_ask(self, user_id: str, question: OpenQuestion, now: datetime) -> bool:
        user = self.user(user_id)
        if user is None:
            return False
        if user_id not in self.eligible:
            self.eligible[user_id] = frozenset(
                q.question_id for q in eligible_for(user, now=now, questions=self.groups)
            )
        return question.question_id in self.eligible[user_id]

    def asked(self, user_id: str) -> None:
        self.eligible.pop(user_id, None)


def _metrics() -> list[MetricRef]:
    from src.repositories import metric_repo
    from src.semantic.metric_owner_routes import live_owners

    owners = live_owners()
    if not owners:
        return []
    return [
        metric_ref(
            str(row["id"]),
            owners[str(row["id"])],
            (row.get("name"), row.get("display_name"), *(row.get("synonyms") or [])),
        )
        for row in metric_repo().list()
        if str(row["id"]) in owners
    ]


def _curators_by_domain() -> dict[str, list[str]]:
    from src.corporate_memory.who_decides import curated_domains_by_person

    by_domain: dict[str, list[str]] = {}
    for user_id, domains in sorted(curated_domains_by_person().items()):
        for domain_id in domains:
            by_domain.setdefault(domain_id, []).append(user_id)
    return by_domain


def _decision_owners_by_domain() -> dict[str, list[str]] | None:
    if not owners_on():
        return None
    from src.company_decisions.routing import owners_by_domain

    return owners_by_domain()


def load_context(groups: list[OpenQuestion]) -> RoutingContext:
    from app.notifications import admin_recipients
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import memory_signals_repo

    return RoutingContext(
        metrics=_metrics(),
        teachers_by_topic=memory_signals_repo().teachers_by_topic(reader=MemoryReader.organisation()),
        curators_by_domain=_curators_by_domain(),
        admins=sorted(str(r["id"]) for r in admin_recipients()),
        groups=groups,
        curator_passes=memory_question_asks_repo().curator_passes(channel=INBOX),
        decision_owners_by_domain=_decision_owners_by_domain(),
    )


def dropped_suggestions(groups: Sequence[OpenQuestion]) -> set[str]:
    context = RoutingContext(
        metrics=[],
        teachers_by_topic={},
        curators_by_domain=_curators_by_domain(),
        admins=[],
        groups=list(groups),
        curator_passes=memory_question_asks_repo().curator_passes(channel=INBOX),
    )
    return {q.question_id for q in groups if context.suggestion_dropped(q)}


def asked_question_keys_list() -> list[str]:
    return memory_question_asks_repo().open_question_keys(channel=INBOX)


def asked_question_keys() -> set[str]:
    return set(asked_question_keys_list())


def askable(question: OpenQuestion) -> bool:
    return any(is_question(w.subject) for w in question.wordings)


def ask_order(questions: Sequence[OpenQuestion]) -> list[OpenQuestion]:
    return sorted(
        questions,
        key=lambda q: (
            -q.distinct_users,
            -q.signals,
            q.first_seen_at.timestamp() if q.first_seen_at else 0.0,
            q.question_id,
        ),
    )


def event_key(ask_id: str) -> str:
    return f"{EVENT_PREFIX}{ask_id}"


def inbox_path() -> str:
    return "/inbox?tab=needs_you"


def _notify(row: Mapping[str, Any], question: OpenQuestion) -> None:
    from app.notifications import publish_notification

    ask_id = str(row["id"])
    people = "1 person" if question.distinct_users == 1 else f"{question.distinct_users} people"
    publish_notification(
        str(row["user_id"]),
        {
            "kind": KIND,
            "event_key": event_key(ask_id),
            "title": f"Do you know? {question.subject}",
            "body": f"Asked by {people} · You may know the answer",
            "url": inbox_path(),
            "target_type": TARGET_TYPE,
            "target_id": ask_id,
        },
    )


def _resolve(ask_id: str, resolution: str, *, by_user_id: str | None = None) -> None:
    from app.notifications import resolve_notifications

    resolve_notifications(event_key(ask_id), resolution, by_user_id=by_user_id)


def route(question: OpenQuestion, context: RoutingContext, now: datetime) -> dict[str, Any] | None:
    for candidate in context.candidates(question):
        if not context.may_ask(candidate.user_id, question, now):
            continue
        row = memory_question_asks_repo().record(
            question_id=question.question_id,
            question_key=question.question_key,
            subject=question.subject,
            user_id=candidate.user_id,
            channel=INBOX,
            routed_as=candidate.reason,
        )
        context.asked(candidate.user_id)
        if row is None:
            continue
        _notify(row, question)
        return row
    return None


def expire(now: datetime) -> int:
    expired = memory_question_asks_repo().expire_before(now - ASK_TTL, channel=INBOX)
    for row in expired:
        _resolve(str(row["id"]), "No answer within a week")
    return len(expired)


def _group_for(question_id: str, groups: Sequence[OpenQuestion]) -> OpenQuestion | None:
    return next((g for g in groups if any(w.question_id == question_id for w in g.wordings)), None)


def visible_lookalikes(
    user: Mapping[str, Any], question: OpenQuestion, groups: Sequence[OpenQuestion]
) -> list[tuple[str, str]]:
    by_words = [(other, subject) for other, subject in question.suggested if other not in question.meaning_only]
    if not by_words:
        return []
    wanted = {other for other, _ in by_words}
    allowed = meant_for_ids(user, [g for g in groups if g.question_id in wanted])
    return [(other, subject) for other, subject in by_words if other in allowed][:LOOKALIKES_SHOWN]


def _inline_for(
    user_id: str, question: OpenQuestion, groups: Sequence[OpenQuestion], context: RoutingContext
) -> set[str]:
    user = context.user(user_id)
    if user is None:
        return set()
    return {other for other, _ in visible_lookalikes(user, question, groups)}


def _covered_inline(groups: Sequence[OpenQuestion], context: RoutingContext) -> set[str]:
    covered: set[str] = set()
    for row in memory_question_asks_repo().open_for_keys(asked_question_keys_list(), channel=INBOX):
        question = _group_for(str(row["question_id"]), groups)
        user = context.user(str(row["user_id"]))
        if question is None or user is None or question.question_id not in meant_for_ids(user, [question]):
            continue
        covered |= _inline_for(str(row["user_id"]), question, groups, context)
    return covered


def unasked_open_question_count() -> int:
    from src.repositories import instance_mirror_repo

    groups = routed_open_groups()
    pending = asked_question_keys()
    covered = _covered_inline(groups, load_context(groups))
    own = instance_mirror_repo().own_threads([thread for g in groups for thread in g.threads])
    return sum(
        1
        for g in groups
        if g.is_question and not pending & set(g.member_keys) and g.question_id not in covered and own & set(g.threads)
    )


def close_settled_elsewhere(groups: Sequence[OpenQuestion] | None = None) -> int:
    open_keys = {key for g in (routed_open_groups() if groups is None else groups) for key in g.member_keys}
    repo = memory_question_asks_repo()
    closed = 0
    for row in repo.open_for_keys(asked_question_keys_list(), channel=INBOX):
        if str(row["question_key"]) in open_keys:
            continue
        outcome, signal, resolution = _closed_outcome(row)
        if repo.settle(str(row["id"]), user_id=str(row["user_id"]), outcome=outcome, answer_signal_id=signal):
            _resolve(str(row["id"]), resolution)
            closed += 1
    return closed


def _closed_outcome(row: Mapping[str, Any]) -> tuple[str, str | None, str]:
    try:
        question = find_open_question(str(row["question_id"]))
    except OpenQuestionError:
        return OUTCOME_EXPIRED, None, "This question was settled elsewhere"
    if question.decided_by == str(row["user_id"]) and question.status in SAME_PERSON:
        signal = question.answer_signal_id if question.status == OUTCOME_ANSWERED else None
        return question.status, signal, SAME_PERSON[question.status]
    return OUTCOME_EXPIRED, None, "This question was settled elsewhere"


def _settled_meanwhile(ask_id: str, outcome: str) -> bool:
    row = memory_question_asks_repo().get(ask_id)
    return row is not None and row["outcome"] == outcome


def run_asks(now: datetime | None = None) -> dict[str, int]:
    from src.repositories import instance_mirror_repo

    if not asks_on():
        return {"asked": 0, "expired": 0, "skipped": 1}
    now = now or datetime.now(UTC)
    with memory_question_asks_repo().routing_lock():
        expired = expire(now)
        groups = routed_open_groups()
        expired += close_settled_elsewhere(groups)
        pending = asked_question_keys() | passed_to_owners()
        own = instance_mirror_repo().own_threads([thread for q in groups for thread in q.threads])
        waiting = ask_order(
            [q for q in groups if askable(q) and not pending & set(q.member_keys) and own & set(q.threads)]
        )
        context = load_context(groups)
        covered = _covered_inline(groups, context)
        asked = 0
        for question in waiting:
            if question.question_id in covered:
                continue
            row = route(question, context, now)
            if row is not None:
                asked += 1
                covered |= _inline_for(str(row["user_id"]), question, groups, context)
    return {"asked": asked, "expired": expired, "skipped": 0}


def passed_to_owners() -> set[str]:
    if not owners_on():
        return set()
    from app.instance_config import get_company_decisions_enabled
    from src.repositories import decision_requests_repo

    return decision_requests_repo().passed_question_keys() if get_company_decisions_enabled() else set()


def _domain_context(groups: list[OpenQuestion]) -> RoutingContext:
    return RoutingContext(
        metrics=[],
        teachers_by_topic={},
        curators_by_domain=_curators_by_domain(),
        admins=[],
        groups=groups,
        curator_passes=memory_question_asks_repo().curator_passes(channel=INBOX),
    )


def curated_domain_of(user_id: str, question: OpenQuestion, groups: list[OpenQuestion]) -> str | None:
    context = _domain_context(groups)
    domain_id = context.domain_for(question)
    if domain_id is None or user_id not in context.curators_by_domain.get(domain_id, []):
        return None
    return domain_id


def may_pass_on(user: Mapping[str, Any], row: Mapping[str, Any], question: OpenQuestion | None) -> bool:
    from app.instance_config import get_company_decisions_enabled

    if question is None or row["outcome"] is not None or not owners_on() or not get_company_decisions_enabled():
        return False
    return curated_domain_of(str(user["id"]), question, routed_open_groups()) is not None


def pass_on(ask_id: str, *, user: Mapping[str, Any], reason: str) -> tuple[dict[str, Any], dict[str, Any]]:
    from app.instance_config import get_company_decisions_enabled
    from src.company_decisions.errors import DecisionError
    from src.company_decisions.requests import caller_for, pass_question_on

    user_id = str(user["id"])
    row = _own_open_ask(ask_id, user_id)
    if not owners_on() or not get_company_decisions_enabled():
        raise OpenQuestionError("not_found", 404)
    if row["outcome"] is not None:
        raise OpenQuestionError("ask_settled", 409)
    if not _meant_for(user, row):
        raise OpenQuestionError("ask_not_found", 404)
    groups = routed_open_groups()
    question = _group_for(str(row["question_id"]), groups)
    if question is None:
        raise OpenQuestionError("ask_not_found", 404)
    domain_id = curated_domain_of(user_id, question, groups)
    if domain_id is None:
        raise OpenQuestionError("not_a_curator", 403)
    try:
        request, _outcome = pass_question_on(
            caller_for(dict(user), person_credential=True, via="web"), question.question_id, domain_id, reason
        )
    except DecisionError as exc:
        raise OpenQuestionError(exc.code, exc.status) from exc
    settled = memory_question_asks_repo().settle(ask_id, user_id=user_id, outcome=OUTCOME_ESCALATED)
    if settled is None:
        raise OpenQuestionError("ask_settled", 409)
    _resolve(ask_id, PASSED_TO_OWNERS, by_user_id=user_id)
    return settled, request


def _own_open_ask(ask_id: str, user_id: str) -> dict[str, Any]:
    row = memory_question_asks_repo().get(ask_id)
    if row is None or str(row["user_id"]) != user_id or row["channel"] != INBOX:
        raise OpenQuestionError("ask_not_found", 404)
    return row


def _still_open(question_id: str) -> bool:
    try:
        return find_open_question(question_id).status == QUESTION_OPEN
    except OpenQuestionError:
        return False


def _meant_for(user: Mapping[str, Any], row: Mapping[str, Any]) -> bool:
    if row["outcome"] is not None:
        return True
    question_id = str(row["question_id"])
    return _still_open(question_id) and still_meant_for(user, question_id)


def ask_detail(ask_id: str, *, user: Mapping[str, Any]) -> tuple[dict[str, Any], OpenQuestion | None]:
    row = _own_open_ask(ask_id, str(user["id"]))
    if row["outcome"] is not None:
        return row, None
    if not _meant_for(user, row):
        raise OpenQuestionError("ask_not_found", 404)
    groups = routed_open_groups()
    question = _group_for(str(row["question_id"]), groups)
    if question is None:
        return row, None
    return row, replace(question, suggested=visible_lookalikes(user, question, groups))


def answer(ask_id: str, *, user: Mapping[str, Any], text: str, merge_question_ids: Sequence[str]) -> dict[str, Any]:
    user_id = str(user["id"])
    row = _own_open_ask(ask_id, user_id)
    if row["outcome"] is not None:
        raise OpenQuestionError("ask_settled", 409)
    if not _meant_for(user, row):
        raise OpenQuestionError("ask_not_found", 404)
    if merge_question_ids:
        groups = routed_open_groups()
        question = _group_for(str(row["question_id"]), groups)
        offered = {other for other, _ in visible_lookalikes(user, question, groups)} if question else set()
        if not set(merge_question_ids) <= offered:
            raise OpenQuestionError("not_a_suggested_merge", 422)
        merge_open_questions([str(row["question_id"]), *merge_question_ids], actor_id=user_id)
    try:
        answer_ask(ask_id, user=user, answer=text)
    except OpenQuestionError as exc:
        if exc.code != "ask_settled" or not _settled_meanwhile(ask_id, OUTCOME_ANSWERED):
            raise
    _resolve(ask_id, "You answered", by_user_id=user_id)
    settled = memory_question_asks_repo().get(ask_id)
    _close_others(ask_id, str(row["question_id"]), settled=settled)
    return settled


def _close_others(ask_id: str, question_id: str, *, settled: Mapping[str, Any]) -> None:
    try:
        keys = set(find_open_question(question_id).member_keys)
    except OpenQuestionError:
        return
    repo = memory_question_asks_repo()
    for other in repo.open_for_keys(sorted(keys), channel=INBOX):
        other_id, other_user = str(other["id"]), str(other["user_id"])
        if other_id == ask_id:
            continue
        if other_user == str(settled["user_id"]):
            outcome, resolution = settled["outcome"], SAME_PERSON[settled["outcome"]]
        else:
            outcome, resolution = OUTCOME_EXPIRED, OTHER_PERSON[settled["outcome"]]
        signal = settled.get("answer_signal_id") if outcome == OUTCOME_ANSWERED else None
        if repo.settle(other_id, user_id=other_user, outcome=outcome, answer_signal_id=signal) is not None:
            _resolve(other_id, resolution)


def not_me(ask_id: str, *, user_id: str, now: datetime | None = None) -> dict[str, Any]:
    row = _own_open_ask(ask_id, user_id)
    decline_ask(ask_id, user_id=user_id)
    _resolve(ask_id, "You passed this on", by_user_id=user_id)
    _reroute(str(row["question_id"]), now or datetime.now(UTC))
    return memory_question_asks_repo().get(ask_id)


def _queue_follow_up_run() -> None:
    from src.repositories import jobs_repo

    jobs_repo().enqueue(JOB_KIND, {"reason": "not_me"}, idempotency_key=f"{JOB_KIND}:follow-up")


def _reroute(question_id: str, now: datetime) -> None:
    if not asks_on():
        return
    try:
        with memory_question_asks_repo().routing_lock(wait=False) as held:
            if not held:
                _queue_follow_up_run()
                return
            groups = routed_open_groups()
            question = next(
                (g for g in groups if any(w.question_id == question_id for w in g.wordings) and askable(g)), None
            )
            if question is not None and not asked_question_keys() & set(question.member_keys):
                route(question, load_context(groups), now)
    except Exception:
        logger.warning("re-routing question %s after not-me failed", question_id, exc_info=True)


def dismiss(ask_id: str, *, user: Mapping[str, Any], note: str | None) -> dict[str, Any]:
    user_id = str(user["id"])
    row = _own_open_ask(ask_id, user_id)
    try:
        dismiss_ask(ask_id, user=user, note=note)
    except OpenQuestionError as exc:
        if exc.code != "ask_settled" or not _settled_meanwhile(ask_id, OUTCOME_DISMISSED):
            raise
    _resolve(ask_id, "You dismissed this question", by_user_id=user_id)
    settled = memory_question_asks_repo().get(ask_id)
    _close_others(ask_id, str(row["question_id"]), settled=settled)
    return settled


def my_asks(user: Mapping[str, Any]) -> list[dict[str, Any]]:
    rows = memory_question_asks_repo().open_for_user(str(user["id"]), channel=INBOX)
    return [row for row in rows if _meant_for(user, row)]


def health(*, since: datetime) -> dict[str, int] | None:
    if not asks_on():
        return None
    repo = memory_question_asks_repo()
    return {"asked": repo.counts_since(since, channel=INBOX)["asked"], **repo.settled_since(since, channel=INBOX)}
