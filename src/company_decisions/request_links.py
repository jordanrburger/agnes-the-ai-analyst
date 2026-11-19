from __future__ import annotations

from collections.abc import Callable
from typing import Any

from sqlalchemy.engine import Connection

from src.company_decisions import request_notify

Hook = Callable[[Connection, dict[str, Any]], None]


def question_upsert(question_key: str, decided_by: str | None) -> Callable[[Connection, str], None]:
    from src.corporate_memory.open_questions import close_group, group_for_key
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import memory_open_questions_repo
    from src.repositories.decision_requests_pg import question_id_for
    from src.repositories.memory_open_questions_pg import QUESTION_DECIDED

    questions = memory_open_questions_repo()
    group = group_for_key(question_key)

    threads = group.threads if group is not None else []

    def upsert(conn: Connection, decision_id: str) -> None:
        existing = questions.get(question_key, conn=conn, reader=MemoryReader.organisation())
        if (
            existing is not None
            and existing["status"] != QUESTION_DECIDED
            and not set(threads) - set(existing.get("considered_threads") or [])
        ):
            return
        if group is not None:
            close_group(
                group,
                status=QUESTION_DECIDED,
                actor_id=decided_by,
                note=None,
                answer_signal_id=None,
                decision_id=decision_id,
                conn=conn,
            )
            return
        questions.decide(
            question_key=question_key,
            question_id=question_id_for(question_key),
            status=QUESTION_DECIDED,
            decided_by=decided_by,
            note=None,
            answer_signal_id=None,
            considered_threads=threads,
            decision_id=decision_id,
            conn=conn,
        )

    return upsert


def request_closer(decision: dict[str, Any]) -> Hook | None:
    if not decision.get("request_id") or not decision.get("question_key"):
        return None
    from src.repositories import decision_requests_repo

    upsert = question_upsert(decision["question_key"], decision.get("decided_by_user_id"))

    def close(conn: Connection, confirmed: dict[str, Any]) -> None:
        decision_requests_repo().close_for_confirmed(conn, confirmed, upsert)

    return close


def request_reopener() -> Hook:
    from src.repositories import decision_requests_repo

    def reopen(conn: Connection, rejected: dict[str, Any]) -> None:
        decision_requests_repo().clear_pending(conn, rejected["id"])

    return reopen


def announce_answered(decision: dict[str, Any], actor_id: str | None) -> None:
    if not decision.get("request_id"):
        return
    from src.repositories import decision_requests_repo

    request = decision_requests_repo().get(decision["request_id"])
    if request is not None and request["status"] == "decided" and request["decision_id"] == decision["id"]:
        request_notify.resolved(request, decision, actor_id)
        announce_to_askers(request, decision, actor_id)


def announce_to_askers(request: dict[str, Any], decision: dict[str, Any], actor_id: str | None) -> None:
    if not request.get("question_key"):
        return
    from src.corporate_memory.question_decide import announce_request_decision
    from src.repositories import decision_requests_repo

    told = set(decision_requests_repo().voters(request["id"])) | {request["requested_by"]}
    announce_request_decision(request["question_key"], decision, actor_id, already_told=told)


def replacement_hook(old_id: str | None) -> Hook | None:
    if old_id is None:
        return None
    from src.repositories import memory_open_questions_repo

    def repoint(conn: Connection, row: dict[str, Any]) -> None:
        new_id = None if row["id"] == old_id else row["id"]
        memory_open_questions_repo().repoint_decision(old_id, new_id, conn=conn)

    return repoint


def chained(*hooks: Hook | None) -> Hook | None:
    present = [hook for hook in hooks if hook is not None]
    if not present:
        return None

    def run(conn: Connection, row: dict[str, Any]) -> None:
        for hook in present:
            hook(conn, row)

    return run
