from __future__ import annotations

from collections.abc import Iterable, Sequence
from enum import StrEnum
from typing import Any


class SubjectKind(StrEnum):
    DIGEST_VERSION = "digest_version"
    MEMORY_REVISION = "memory_revision"
    AGENT_MEMORY = "agent_memory"
    CHAT_TURN = "chat_turn"


def record(subject_kind: SubjectKind, subject_id: str, files: Sequence[tuple[str, str]]) -> None:
    from src.repositories import sp_content_dependencies_repo

    sp_content_dependencies_repo().record(str(subject_kind), subject_id, files)


def states_for(subject_kind: SubjectKind, ids: Iterable[str]) -> dict[str, list[dict[str, Any]]]:
    from src.repositories import sp_content_dependencies_repo

    return sp_content_dependencies_repo().states_for(str(subject_kind), ids)
