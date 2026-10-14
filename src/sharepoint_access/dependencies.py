from __future__ import annotations

from collections.abc import Iterable, Sequence
from enum import StrEnum
from typing import Any


class SubjectKind(StrEnum):
    DIGEST_VERSION = "digest_version"
    MEMORY_REVISION = "memory_revision"
    AGENT_MEMORY = "agent_memory"
    CHAT_TURN = "chat_turn"
    CHAT_DELIVERY = "chat_delivery"


def record(
    subject_kind: SubjectKind, subject_id: str, files: Sequence[tuple[str, str]], *, anchor: bool = False
) -> None:
    from src.repositories import sp_content_dependencies_repo

    sp_content_dependencies_repo().record(str(subject_kind), subject_id, files, anchor=anchor)


def add(
    subject_kind: SubjectKind, subject_id: str, files: Sequence[tuple[str, str]], *, anchored: bool = False
) -> bool:
    from src.repositories import sp_content_dependencies_repo

    return sp_content_dependencies_repo().add(str(subject_kind), subject_id, files, anchored=anchored)


def open_chat_turn(turn_id: str, session_subject: str, user_subject: str | None) -> bool:
    from src.repositories import sp_content_dependencies_repo

    return sp_content_dependencies_repo().open_chat_turn(turn_id, session_subject, user_subject)


def mark_unknown(subject_kind: SubjectKind, subject_id: str) -> None:
    from src.repositories import sp_content_dependencies_repo

    sp_content_dependencies_repo().mark_unknown(str(subject_kind), subject_id)


def delete(subject_kind: SubjectKind, subject_id: str) -> None:
    from src.repositories import sp_content_dependencies_repo

    sp_content_dependencies_repo().delete(str(subject_kind), subject_id)


def file_rows(subject_kind: SubjectKind, ids: Iterable[str]) -> list[tuple[str, str]]:
    rows: dict[tuple[str, str], None] = {}
    for states in states_for(subject_kind, ids).values():
        for state in states:
            if state["record_kind"] == "file" and state["corpus_file_id"] and state["sha256"]:
                rows[(state["corpus_file_id"], state["sha256"])] = None
    return list(rows)


def states_for(subject_kind: SubjectKind, ids: Iterable[str]) -> dict[str, list[dict[str, Any]]]:
    from src.repositories import sp_content_dependencies_repo

    return sp_content_dependencies_repo().states_for(str(subject_kind), ids)
