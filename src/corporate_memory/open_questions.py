from __future__ import annotations

from src.corporate_memory.scope import MemoryReader

import hashlib
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from src.corporate_memory.explicit_capture import prepare_statement
from src.corporate_memory.retrieval import lexical_score
from src.repositories import memory_open_questions_repo, memory_signals_repo
from src.repositories.improvement_proposals_pg import normalise_statement
from src.repositories.memory_open_questions_pg import QUESTION_ANSWERED, QUESTION_DISMISSED
from src.repositories.memory_signals_pg import ORIGIN_OPEN_QUESTION
from src.session_analysis.record import SIGNALS_PROMPT_VERSION

QUESTION_OPEN = "open"
PARAPHRASE_SCORE = 0.5
PARAPHRASE_POOL = 1000
DETAIL_CONVERSATIONS = 200


class OpenQuestionError(Exception):
    def __init__(self, code: str, status: int) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


@dataclass
class OpenQuestion:
    question_id: str
    question_key: str
    subject: str
    status: str
    reopened: bool
    signals: int
    distinct_users: int
    conversations: int
    first_seen_at: datetime | None
    last_seen_at: datetime | None
    samples: list[dict[str, Any]] = field(default_factory=list)
    decided_by: str | None = None
    decided_at: datetime | None = None
    answer_signal_id: str | None = None
    note: str | None = None
    versions: dict[str, int] = field(default_factory=dict)
    topics: list[dict[str, Any]] = field(default_factory=list)
    paraphrases: list[str] = field(default_factory=list)


@dataclass
class OpenQuestionDetail:
    question: OpenQuestion
    conversations: list[dict[str, Any]]
    group_signals: int
    group_distinct_users: int
    group_conversations: int


def _question(row: dict[str, Any]) -> OpenQuestion:
    reopened = bool(row["reopened"])
    decided = row["decided_status"]
    return OpenQuestion(
        question_id=row["question_id"],
        question_key=row["k"],
        subject=" ".join(str(row["subject"]).split()),
        status=decided if decided and not reopened else QUESTION_OPEN,
        reopened=reopened,
        signals=int(row["signals"]),
        distinct_users=int(row["distinct_users"]),
        conversations=int(row["conversations"]),
        first_seen_at=row["first_seen_at"],
        last_seen_at=row["last_seen_at"],
        samples=list(row["samples"] or []),
        decided_by=row["decided_by"],
        decided_at=row["decided_at"],
        answer_signal_id=row["answer_signal_id"],
        note=row["note"],
        versions={str(version): int(n) for version, n in (row.get("versions") or {}).items()},
    )


def _topics_by_key(keys: list[str]) -> dict[str, list[dict[str, Any]]]:
    by_key: dict[str, list[dict[str, Any]]] = {}
    for row in memory_open_questions_repo().topics(
        keys, prompt_version=SIGNALS_PROMPT_VERSION, reader=MemoryReader.organisation()
    ):
        by_key.setdefault(row["k"], []).append(
            {"topic_id": row["topic_id"], "topic_name": row["topic_name"], "conversations": int(row["conversations"])}
        )
    return by_key


def paraphrase_groups(questions: list[OpenQuestion]) -> dict[str, list[OpenQuestion]]:
    parent = {q.question_key: q.question_key for q in questions}

    def root(key: str) -> str:
        while parent[key] != key:
            parent[key] = parent[parent[key]]
            key = parent[key]
        return key

    by_topic: dict[str, list[OpenQuestion]] = {}
    for question in questions:
        if question.topics:
            by_topic.setdefault(question.topics[0]["topic_id"], []).append(question)
    for members in by_topic.values():
        for i, left in enumerate(members):
            for right in members[i + 1 :]:
                if lexical_score(left.subject, right.subject) >= PARAPHRASE_SCORE:
                    parent[root(left.question_key)] = root(right.question_key)
    groups: dict[str, list[OpenQuestion]] = {}
    for question in questions:
        groups.setdefault(root(question.question_key), []).append(question)
    return {q.question_key: groups[root(q.question_key)] for q in questions}


def _enrich(questions: list[OpenQuestion]) -> dict[str, list[OpenQuestion]]:
    pool_rows = memory_open_questions_repo().groups(
        prompt_version=SIGNALS_PROMPT_VERSION,
        include_decided=True,
        limit=PARAPHRASE_POOL,
        reader=MemoryReader.organisation(),
    )
    pool = {row["k"]: _question(row) for row in pool_rows}
    for question in questions:
        pool.setdefault(question.question_key, question)
    topics = _topics_by_key(list(pool))
    for question in pool.values():
        question.topics = topics.get(question.question_key, [])
    groups = paraphrase_groups(list(pool.values()))
    for question in questions:
        question.topics = pool[question.question_key].topics
        question.paraphrases = sorted(
            other.question_id for other in groups[question.question_key] if other.question_key != question.question_key
        )
    return groups


def list_open_questions(*, include_decided: bool, limit: int) -> list[OpenQuestion]:
    rows = memory_open_questions_repo().groups(
        prompt_version=SIGNALS_PROMPT_VERSION,
        include_decided=include_decided,
        limit=limit,
        reader=MemoryReader.organisation(),
    )
    questions = [_question(row) for row in rows]
    _enrich(questions)
    return questions


def get_open_question(question_id: str) -> OpenQuestionDetail:
    question = _find(question_id)
    group = _enrich([question])[question.question_key]
    ids = {member.question_key: member.question_id for member in group}
    rows = memory_open_questions_repo().conversations(
        list(ids), prompt_version=SIGNALS_PROMPT_VERSION, reader=MemoryReader.organisation()
    )
    seen: set[tuple[str, str]] = set()
    own = []
    for row in rows:
        if row["k"] == question.question_key and (row["source"], row["thread_id"]) not in seen:
            seen.add((row["source"], row["thread_id"]))
            own.append(row)
    own = own[:DETAIL_CONVERSATIONS]
    return OpenQuestionDetail(
        question=question,
        conversations=[
            {
                "source": row["source"],
                "thread_id": row["thread_id"],
                "conversation_end": row["conversation_end"],
                "prompt_version": int(row["prompt_version"]),
                "topic_id": row["topic_id"],
                "topic_name": row["topic_name"],
            }
            for row in own
        ],
        group_signals=len(rows),
        group_distinct_users=len({row["user_id"] for row in rows if row["user_id"]}),
        group_conversations=len({(row["source"], row["thread_id"]) for row in rows}),
    )


def _find(question_id: str) -> OpenQuestion:
    rows = memory_open_questions_repo().groups(
        prompt_version=SIGNALS_PROMPT_VERSION, include_decided=True, limit=1, question_id=question_id, reader=MemoryReader.organisation())
    if not rows:
        raise OpenQuestionError("question_not_found", 404)
    return _question(rows[0])


def _threads(question: OpenQuestion) -> list[str]:
    return memory_open_questions_repo().threads(question.question_key, prompt_version=SIGNALS_PROMPT_VERSION, reader=MemoryReader.organisation())


def _decide(
    question: OpenQuestion,
    *,
    status: str,
    actor_id: str,
    note: str | None,
    answer_signal_id: str | None,
    threads: list[str],
) -> OpenQuestion:
    memory_open_questions_repo().decide(
        question_key=question.question_key,
        question_id=question.question_id,
        status=status,
        decided_by=actor_id,
        note=note,
        answer_signal_id=answer_signal_id,
        considered_threads=threads,
    )
    return _find(question.question_id)


def _answer_capture_id(question: OpenQuestion, threads: list[str], statement: str) -> str:
    material = "\x1f".join([question.question_id, *threads, normalise_statement(statement)])
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:32]


def answer_open_question(question_id: str, *, answer: str, actor_id: str) -> OpenQuestion:
    if not (answer or "").strip():
        raise OpenQuestionError("empty_answer", 422)
    question = _find(question_id)
    if question.status != QUESTION_OPEN:
        raise OpenQuestionError("question_decided", 409)
    threads = _threads(question)
    prepared = prepare_statement(answer)
    signal = memory_signals_repo().record_direct(
        origin=ORIGIN_OPEN_QUESTION,
        source=ORIGIN_OPEN_QUESTION,
        thread_id=question.question_id,
        capture_id=_answer_capture_id(question, threads, prepared.statement),
        user_id=actor_id,
        subject=question.subject,
        statement=prepared.statement,
        pii_findings=prepared.pii_findings,
        confirmed_by_user=True,
    )
    if signal is None:
        raise OpenQuestionError("question_decided", 409)
    decided = _decide(
        question,
        status=QUESTION_ANSWERED,
        actor_id=actor_id,
        note=None,
        answer_signal_id=signal["id"],
        threads=threads,
    )
    _enqueue()
    return decided


def dismiss_open_question(question_id: str, *, actor_id: str, note: str | None) -> OpenQuestion:
    question = _find(question_id)
    return _decide(
        question,
        status=QUESTION_DISMISSED,
        actor_id=actor_id,
        note=note,
        answer_signal_id=None,
        threads=_threads(question),
    )


def reopen_open_question(question_id: str) -> None:
    question = _find(question_id)
    memory_open_questions_repo().delete(question.question_key)


def _enqueue() -> bool:
    from app.worker.kinds_corporate_memory import enqueue_direct_improvement

    return enqueue_direct_improvement()
