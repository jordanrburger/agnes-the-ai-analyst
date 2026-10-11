from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from src.corporate_memory.explicit_capture import prepare_statement
from src.repositories import memory_open_questions_repo, memory_signals_repo
from src.repositories.improvement_proposals_pg import normalise_statement
from src.repositories.memory_open_questions_pg import QUESTION_ANSWERED, QUESTION_DISMISSED
from src.repositories.memory_signals_pg import ORIGIN_OPEN_QUESTION
from src.session_analysis.record import SIGNALS_PROMPT_VERSION

QUESTION_OPEN = "open"
GROUP_SCAN_LIMIT = 1000
SAMPLES_SHOWN = 3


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
    samples: list[dict[str, Any]]
    threads: set[str] = field(default_factory=set)
    decided_by: str | None = None
    decided_at: datetime | None = None
    answer_signal_id: str | None = None
    note: str | None = None


def question_id_for(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def _merge(target: OpenQuestion, row: dict[str, Any]) -> None:
    target.signals += int(row["signals"])
    target.conversations += int(row["conversations"])
    target.distinct_users = max(target.distinct_users, int(row["distinct_users"]))
    target.threads |= set(row["threads"] or [])
    target.samples = sorted(
        [*target.samples, *(row["samples"] or [])],
        key=lambda s: str(s.get("conversation_end") or ""),
        reverse=True,
    )
    target.first_seen_at = min(target.first_seen_at, row["first_seen_at"])
    if row["last_seen_at"] > target.last_seen_at:
        target.last_seen_at = row["last_seen_at"]
        target.subject = " ".join(str(row["subject"]).split())


def _grouped() -> dict[str, OpenQuestion]:
    groups: dict[str, OpenQuestion] = {}
    rows = memory_signals_repo().knowledge_missing_groups(prompt_version=SIGNALS_PROMPT_VERSION, limit=GROUP_SCAN_LIMIT)
    for row in rows:
        key = normalise_statement(row["subject"])
        if key in groups:
            _merge(groups[key], row)
            continue
        groups[key] = OpenQuestion(
            question_id=question_id_for(key),
            question_key=key,
            subject=" ".join(str(row["subject"]).split()),
            status=QUESTION_OPEN,
            reopened=False,
            signals=int(row["signals"]),
            distinct_users=int(row["distinct_users"]),
            conversations=int(row["conversations"]),
            first_seen_at=row["first_seen_at"],
            last_seen_at=row["last_seen_at"],
            samples=list(row["samples"] or []),
            threads=set(row["threads"] or []),
        )
    for question in groups.values():
        question.samples = question.samples[:SAMPLES_SHOWN]
    return groups


def _with_state(groups: dict[str, OpenQuestion]) -> list[OpenQuestion]:
    states = memory_open_questions_repo().by_keys(list(groups))
    for key, question in groups.items():
        state = states.get(key)
        if state is None:
            continue
        question.decided_by = state["decided_by"]
        question.decided_at = state["decided_at"]
        question.answer_signal_id = state["answer_signal_id"]
        question.note = state["note"]
        if question.threads - set(state["considered_threads"] or []):
            question.reopened = True
        else:
            question.status = state["status"]
    return list(groups.values())


def list_open_questions(*, include_decided: bool, limit: int) -> list[OpenQuestion]:
    questions = _with_state(_grouped())
    if not include_decided:
        questions = [q for q in questions if q.status == QUESTION_OPEN]
    questions.sort(key=lambda q: q.question_id)
    questions.sort(key=lambda q: (q.distinct_users, q.last_seen_at), reverse=True)
    return questions[:limit]


def _find(question_id: str) -> OpenQuestion:
    for question in _with_state(_grouped()):
        if question.question_id == question_id:
            return question
    raise OpenQuestionError("question_not_found", 404)


def _decide(
    question: OpenQuestion, *, status: str, actor_id: str, note: str | None, answer_signal_id: str | None
) -> OpenQuestion:
    memory_open_questions_repo().decide(
        question_key=question.question_key,
        question_id=question.question_id,
        status=status,
        decided_by=actor_id,
        note=note,
        answer_signal_id=answer_signal_id,
        considered_threads=sorted(question.threads),
    )
    return _find(question.question_id)


def answer_open_question(question_id: str, *, answer: str, actor_id: str) -> OpenQuestion:
    if not (answer or "").strip():
        raise OpenQuestionError("empty_answer", 422)
    question = _find(question_id)
    prepared = prepare_statement(answer)
    signal = memory_signals_repo().record_direct(
        origin=ORIGIN_OPEN_QUESTION,
        source=ORIGIN_OPEN_QUESTION,
        thread_id=question.question_id,
        capture_id=uuid.uuid4().hex,
        user_id=actor_id,
        subject=question.subject,
        statement=prepared.statement,
        pii_findings=prepared.pii_findings,
        confirmed_by_user=True,
    )
    decided = _decide(
        question,
        status=QUESTION_ANSWERED,
        actor_id=actor_id,
        note=None,
        answer_signal_id=signal["id"] if signal else None,
    )
    _enqueue()
    return decided


def dismiss_open_question(question_id: str, *, actor_id: str, note: str | None) -> OpenQuestion:
    question = _find(question_id)
    return _decide(question, status=QUESTION_DISMISSED, actor_id=actor_id, note=note, answer_signal_id=None)


def reopen_open_question(question_id: str) -> None:
    question = _find(question_id)
    memory_open_questions_repo().delete(question.question_key)


def _enqueue() -> bool:
    from app.worker.kinds_corporate_memory import enqueue_direct_improvement

    return enqueue_direct_improvement()
