from __future__ import annotations

import threading
from functools import cache
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from src.corporate_memory.curator_routing import is_question
from src.corporate_memory.knowledge_scope import KnowledgeGroups, load_knowledge_groups
from src.corporate_memory.question_screen import People, blocked_by, load_people
from src.corporate_memory.open_questions import (
    QUESTION_OPEN,
    OpenQuestion,
    OpenQuestionError,
    answer_open_question,
    dismiss_open_question,
    find_open_question,
    open_groups,
)
from src.corporate_memory.retrieval import Embedder, lexical_score
from src.repositories import memory_question_asks_repo, user_group_members_repo, user_preferences_repo

SWITCH = "memory_question_offers"
CHAT = "chat"
INBOX = "inbox"
WEEKLY_ASKS = 3
WINDOW = timedelta(days=7)
TEAM = "team"
PERSONAL = "personal"
MATCH_TOPIC = "topic"
MATCH_EMBEDDING = "embedding"
MATCH_LEXICAL = "lexical"
SAME_TOPIC_LEXICAL = 0.3
CANDIDATE_LIMIT = 200
ANSWER_MAX = 2000
OUTCOME_ANSWERED = "answered"
OUTCOME_NOT_ME = "not_me"
OUTCOME_DISMISSED = "dismissed"
DECISION_WEB = "web"
DECISION_SURFACES = (DECISION_WEB, "claude_code")


@dataclass(frozen=True)
class Offer:
    ask_id: str
    question_id: str
    subject: str
    turn_id: str | None
    outcome: str | None


def offers_on() -> bool:
    from app.switches import switch_value

    from app.chat.user_memory import chat_user_memory_available

    return bool(switch_value("corporate_memory_v2")) and bool(switch_value(SWITCH)) and chat_user_memory_available()


def wants_offers(user: Mapping[str, Any]) -> bool:
    from app.chat.user_memory import user_memory_page_visible

    return user_memory_page_visible(dict(user)) and bool(user_preferences_repo().get_question_offers(str(user["id"])))


def _directory() -> Directory:
    members = user_group_members_repo()

    @cache
    def ids(person: str) -> tuple[str, ...]:
        return tuple(members.list_groups_for_user(person))

    @cache
    def names(person: str) -> tuple[str, ...]:
        return tuple(members.list_group_names_for_user(person))

    return Directory(group_ids_of=ids, group_names_of=names, listed=load_knowledge_groups())


def _domain_ids(user: Mapping[str, Any]) -> frozenset[str] | None:
    from src.corporate_memory.delivery import audience_for

    return audience_for(dict(user)).domain_ids


Reach = frozenset[str] | None
NOBODY: Reach = frozenset()


@dataclass(frozen=True)
class Directory:
    group_ids_of: Callable[[str], Iterable[str]]
    group_names_of: Callable[[str], Iterable[str]]
    listed: KnowledgeGroups | None = None


def signal_reach(hint: str | None, asker: str | None, directory: Directory) -> Reach:
    if hint == PERSONAL or asker is None:
        return NOBODY
    if directory.listed is not None:
        mine = sorted(set(directory.group_names_of(asker)) & set(directory.listed.ids))
        if len(mine) > 1 or (not mine and directory.listed.unresolved):
            return NOBODY
        return frozenset({directory.listed.ids[mine[0]]}) if mine else None
    if hint == TEAM:
        return frozenset(directory.group_ids_of(asker)) or NOBODY
    return None


def reaches(
    question: OpenQuestion,
    user_id: str,
    *,
    domain_ids: frozenset[str] | None,
    directory: Directory,
) -> bool:
    if user_id in question.asker_ids or not question.audiences:
        return False
    if question.domain_id and domain_ids is not None and question.domain_id not in domain_ids:
        return False
    mine = set(directory.group_ids_of(user_id))
    for hint, asker in question.audiences:
        reach = signal_reach(hint, asker, directory)
        if reach is not None and not mine & reach:
            return False
    return True


def _excluded_keys(history: Sequence[Mapping[str, Any]], now: datetime) -> tuple[set[str], int]:
    since = now - WINDOW
    recent = [row for row in history if row["asked_at"] >= since]
    excluded = {row["question_key"] for row in recent}
    excluded.update(row["question_key"] for row in history if row["outcome"] == OUTCOME_NOT_ME)
    return excluded, len(recent)


def _decision_cards_since(user_id: str, since: datetime) -> int:
    from src.repositories import decision_offers_repo

    return sum(
        1
        for row in decision_offers_repo().history(user_id)
        if row["surface"] in DECISION_SURFACES and row["offered_at"] >= since and not row.get("asked_by")
    )


def question_is_offerable(question: OpenQuestion, people: People | None = None) -> bool:
    subjects = [wording.subject for wording in question.wordings] or [question.subject]
    return (
        question.status == QUESTION_OPEN
        and any(is_question(subject) for subject in subjects)
        and blocked_by(subjects, people) is None
    )


def eligible_for(
    user: Mapping[str, Any], *, now: datetime | None = None, questions: Sequence[OpenQuestion] | None = None
) -> list[OpenQuestion]:
    user_id = str(user["id"])
    now = now or datetime.now(UTC)
    excluded, asked = _excluded_keys(memory_question_asks_repo().history(user_id), now)
    if asked + _decision_cards_since(user_id, now - WINDOW) >= WEEKLY_ASKS:
        return []
    directory = _directory()
    people = load_people()
    domain_ids = _domain_ids(user)
    return [
        question
        for question in (open_groups()[:CANDIDATE_LIMIT] if questions is None else questions)
        if question_is_offerable(question, people)
        and not excluded & set(question.member_keys)
        and reaches(question, user_id, domain_ids=domain_ids, directory=directory)
    ]


_VECTORS: dict[tuple[str, str], list[float]] = {}
_VECTORS_LOCK = threading.Lock()


def _vectors(texts: list[str], embed: Embedder) -> list[list[float]] | None:
    from src.ingest.embeddings import builtin_model_key

    model = builtin_model_key()
    with _VECTORS_LOCK:
        missing = [text for text in dict.fromkeys(texts) if (model, text) not in _VECTORS]
    if missing:
        found = embed(missing)
        if found is None or len(found) != len(missing):
            return None
        with _VECTORS_LOCK:
            _VECTORS.update({(model, text): list(vector) for text, vector in zip(missing, found, strict=True)})
    with _VECTORS_LOCK:
        return [_VECTORS[(model, text)] for text in texts]


def _dot(a: Sequence[float], b: Sequence[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=False))


def match(
    text: str,
    candidates: Sequence[OpenQuestion],
    *,
    topic_ids: frozenset[str] = frozenset(),
    embed: Embedder | None = None,
) -> tuple[OpenQuestion, str] | None:
    for question in candidates:
        if topic_ids & {str(topic["topic_id"]) for topic in question.topics}:
            return question, MATCH_TOPIC
    text = " ".join(text.split())
    if not text or not candidates:
        return None
    if embed is not None:
        query = embed([text])
        subjects = _vectors([question.subject for question in candidates], embed)
        if query and subjects is not None:
            scored = [(_dot(query[0], vector), question) for vector, question in zip(subjects, candidates, strict=True)]
            best = max(scored, key=lambda pair: pair[0])
            from src.ingest.embeddings import builtin_same_topic_cosine

            return (best[1], MATCH_EMBEDDING) if best[0] >= builtin_same_topic_cosine() else None
    lexical = max(((lexical_score(text, q.subject), q) for q in candidates), key=lambda pair: pair[0])
    return (lexical[1], MATCH_LEXICAL) if lexical[0] >= SAME_TOPIC_LEXICAL else None


def _offer(row: Mapping[str, Any]) -> Offer:
    return Offer(
        ask_id=str(row["id"]),
        question_id=str(row["question_id"]),
        subject=str(row["subject"]),
        turn_id=row.get("turn_id"),
        outcome=row.get("outcome"),
    )


def still_meant_for(user: Mapping[str, Any], question_id: str) -> bool:
    try:
        question = find_open_question(question_id)
    except OpenQuestionError:
        return False
    subjects = [wording.subject for wording in question.wordings] or [question.subject]
    return blocked_by(subjects, load_people()) is None and reaches(
        question, str(user["id"]), domain_ids=_domain_ids(user), directory=_directory()
    )


def _visible(row: Mapping[str, Any] | None, user: Mapping[str, Any]) -> Offer | None:
    if row is None:
        return None
    if row["outcome"] is None and not still_meant_for(user, str(row["question_id"])):
        return None
    return _offer(row)


def offer_for_chat(chat_id: str, user: Mapping[str, Any]) -> Offer | None:
    return _visible(memory_question_asks_repo().for_chat(chat_id), user)


def _topic_ids(chat_id: str) -> frozenset[str]:
    topic = memory_question_asks_repo().topic_of("chat", chat_id)
    return frozenset({str(topic)}) if topic else frozenset()


def _embedder() -> Embedder | None:
    from src.corporate_memory.retrieval import default_embedder

    return default_embedder()


def offer_after_turn(
    user: Mapping[str, Any], *, chat_id: str, turn_id: str, text: str, now: datetime | None = None
) -> Offer | None:
    existing = memory_question_asks_repo().for_chat(chat_id)
    if existing is not None:
        return _visible(existing, user)
    from src.repositories import decision_offers_repo

    if decision_offers_repo().for_conversation(DECISION_WEB, chat_id) is not None:
        return None
    user_id = str(user["id"])
    if not wants_offers(user):
        return None
    candidates = eligible_for(user, now=now)
    if not candidates:
        return None
    found = match(text, candidates, topic_ids=_topic_ids(chat_id), embed=_embedder())
    if found is None:
        return None
    question, how = found
    row = memory_question_asks_repo().record(
        question_id=question.question_id,
        question_key=question.question_key,
        subject=question.subject,
        user_id=user_id,
        channel=CHAT,
        chat_id=chat_id,
        turn_id=turn_id,
        match=how,
    )
    if row is None:
        return _visible(memory_question_asks_repo().for_chat(chat_id), user)
    return _offer(row)


def _own_open_ask(ask_id: str, user_id: str) -> dict[str, Any]:
    row = memory_question_asks_repo().get(ask_id)
    if row is None or row["user_id"] != user_id:
        raise OpenQuestionError("ask_not_found", 404)
    if row["outcome"] is not None:
        raise OpenQuestionError("ask_settled", 409)
    return row


def answer_ask(ask_id: str, *, user: Mapping[str, Any], answer: str) -> Offer:
    if len(answer or "") > ANSWER_MAX:
        raise OpenQuestionError("answer_too_long", 422)
    user_id = str(user["id"])
    row = _own_open_ask(ask_id, user_id)
    if not still_meant_for(user, str(row["question_id"])):
        raise OpenQuestionError("ask_not_found", 404)
    question = answer_open_question(str(row["question_id"]), answer=answer, actor_id=user_id)
    settled = memory_question_asks_repo().settle(
        ask_id, user_id=user_id, outcome=OUTCOME_ANSWERED, answer_signal_id=question.answer_signal_id
    )
    if settled is None:
        raise OpenQuestionError("ask_settled", 409)
    return _offer(settled)


def decline_ask(ask_id: str, *, user_id: str) -> Offer:
    _own_open_ask(ask_id, user_id)
    settled = memory_question_asks_repo().settle(ask_id, user_id=user_id, outcome=OUTCOME_NOT_ME)
    if settled is None:
        raise OpenQuestionError("ask_settled", 409)
    return _offer(settled)


def meant_for_ids(user: Mapping[str, Any], questions: Sequence[OpenQuestion]) -> set[str]:
    people = load_people()
    directory = _directory()
    domain_ids = _domain_ids(user)
    user_id = str(user["id"])
    return {
        question.question_id
        for question in questions
        if question_is_offerable(question, people)
        and reaches(question, user_id, domain_ids=domain_ids, directory=directory)
    }


def dismiss_ask(ask_id: str, *, user: Mapping[str, Any], note: str | None = None) -> Offer:
    from src.repositories import memory_open_questions_repo

    user_id = str(user["id"])
    row = _own_open_ask(ask_id, user_id)
    question_id = str(row["question_id"])
    if not still_meant_for(user, question_id):
        raise OpenQuestionError("ask_not_found", 404)
    with memory_open_questions_repo().question_lock(find_open_question(question_id).question_id) as held:
        if not held or find_open_question(question_id).status != QUESTION_OPEN:
            raise OpenQuestionError("question_decided", 409)
        dismiss_open_question(question_id, actor_id=user_id, note=note)
    settled = memory_question_asks_repo().settle(ask_id, user_id=user_id, outcome=OUTCOME_DISMISSED)
    if settled is None:
        raise OpenQuestionError("ask_settled", 409)
    return _offer(settled)


def loop_health(*, since: datetime) -> dict[str, int] | None:
    if not offers_on():
        return None
    counts = memory_question_asks_repo().counts_since(since, channel=CHAT)
    return {
        "asked": counts["asked"],
        "answered": counts["answered"],
        "not_me": counts["not_me"],
        "unanswered": counts["open"] + counts["expired"] + counts["dismissed"],
    }
