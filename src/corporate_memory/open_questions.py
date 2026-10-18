from __future__ import annotations

from src.corporate_memory.scope import MemoryReader

import hashlib
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from src.corporate_memory.explicit_capture import prepare_statement
from src.repositories import memory_open_questions_repo, memory_signals_repo
from src.repositories.improvement_proposals_pg import normalise_statement
from src.repositories.memory_open_questions_pg import QUESTION_ANSWERED, QUESTION_DECIDED, QUESTION_DISMISSED
from src.repositories.memory_signals_pg import ORIGIN_OPEN_QUESTION
from src.session_analysis.record import SIGNALS_PROMPT_VERSION

QUESTION_OPEN = "open"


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
    decision_id: str | None = None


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
        decision_id=row.get("decision_id"),
    )


def list_open_questions(*, include_decided: bool, limit: int) -> list[OpenQuestion]:
    rows = memory_open_questions_repo().groups(
        prompt_version=SIGNALS_PROMPT_VERSION, include_decided=include_decided, limit=limit, reader=MemoryReader.organisation())
    return [_question(row) for row in rows]


def _find(question_id: str) -> OpenQuestion:
    rows = memory_open_questions_repo().groups(
        prompt_version=SIGNALS_PROMPT_VERSION, include_decided=True, limit=1, question_id=question_id, reader=MemoryReader.organisation())
    if not rows:
        raise OpenQuestionError("question_not_found", 404)
    return _question(rows[0])


def find_open_question(question_id: str) -> OpenQuestion:
    return _find(question_id)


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
    if question.status == QUESTION_DECIDED:
        raise OpenQuestionError("question_decided", 409)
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
