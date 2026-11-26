from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any


class SubjectKind(StrEnum):
    DIGEST_VERSION = "digest_version"
    MEMORY_REVISION = "memory_revision"
    AGENT_MEMORY = "agent_memory"
    CHAT_TURN = "chat_turn"
    CHAT_DELIVERY = "chat_delivery"


@dataclass(frozen=True)
class FileSet:
    files: frozenset[tuple[str, str]] = frozenset()
    unknown: bool = False

    def union(self, other: FileSet) -> FileSet:
        return FileSet(self.files | other.files, self.unknown or other.unknown)

    @property
    def file_ids(self) -> frozenset[str]:
        return frozenset(file_id for file_id, _sha256 in self.files)


KNOWN_EMPTY = FileSet()
UNKNOWN = FileSet(unknown=True)


def _store() -> Any:
    from src.repositories import sp_content_dependencies_repo, use_pg

    return sp_content_dependencies_repo() if use_pg() else None


def record(
    subject_kind: SubjectKind,
    subject_id: str,
    files: Iterable[tuple[str, str]],
    *,
    conn: Any = None,
    anchor: bool = False,
) -> None:
    store = _store()
    if store is None:
        return
    store.record(str(subject_kind), subject_id, sorted(set(files)), conn=conn, anchor=anchor)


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


def forget(subject_kind: SubjectKind, subject_id: str) -> None:
    store = _store()
    if store is not None:
        store.forget(str(subject_kind), subject_id)


def states_for(subject_kind: SubjectKind, ids: Iterable[str]) -> dict[str, list[dict[str, Any]]]:
    store = _store()
    return {} if store is None else store.states_for(str(subject_kind), ids)


def _decode(states: Sequence[dict[str, Any]]) -> FileSet:
    from src.repositories.sp_content_dependencies_pg import RECORD_FILE, RECORD_UNKNOWN

    if not states or any(state["record_kind"] == RECORD_UNKNOWN for state in states):
        return UNKNOWN
    return FileSet(
        frozenset(
            (state["corpus_file_id"], state["sha256"])
            for state in states
            if state["record_kind"] == RECORD_FILE and state["corpus_file_id"]
        )
    )


def file_sets(subject_kind: SubjectKind, ids: Iterable[str]) -> dict[str, FileSet]:
    wanted = list(dict.fromkeys(ids))
    if not wanted:
        return {}
    states = states_for(subject_kind, wanted)
    return {subject_id: _decode(states.get(subject_id, [])) for subject_id in wanted}


def files_for(subject_kind: SubjectKind, ids: Iterable[str]) -> FileSet:
    merged = KNOWN_EMPTY
    for file_set in file_sets(subject_kind, ids).values():
        merged = merged.union(file_set)
    return merged


def session_files(session_ids: Iterable[str]) -> FileSet:
    store = _store()
    wanted = [session_id for session_id in dict.fromkeys(session_ids) if session_id]
    if store is None or not wanted:
        return KNOWN_EMPTY
    turn_ids, untracked = store.turn_ids_for_sessions(wanted)
    merged = files_for(SubjectKind.CHAT_TURN, turn_ids)
    return merged.union(UNKNOWN) if untracked else merged


def sharepoint_files(file_ids: Iterable[str]) -> frozenset[tuple[str, str]]:
    store = _store()
    return frozenset() if store is None else frozenset(store.sharepoint_files(sorted(set(file_ids))))


def protected_documents_enabled() -> bool:
    from src.ingest.document_source_access import reserved_collection_ids
    from src.sharepoint_access.scope import sp_enforced_now

    return sp_enforced_now() or bool(reserved_collection_ids())


def managed_session_subject(session_id: str) -> str:
    return f"managed-documents:{session_id}"


def managed_session_files(session_ids: Iterable[str]) -> dict[str, FileSet]:
    subjects = {managed_session_subject(sid): sid for sid in session_ids if sid}
    return {subjects[key]: _decode(rows) for key, rows in states_for(SubjectKind.CHAT_DELIVERY, subjects).items()}


def mark_managed_session(session_id: str, files: set[tuple[str, str]]) -> None:
    subject = managed_session_subject(session_id)
    if not add(SubjectKind.CHAT_DELIVERY, subject, sorted(files)):
        raise RuntimeError("Managed document dependency unavailable")
    current = managed_session_files([session_id]).get(session_id, UNKNOWN)
    if current.unknown or not files <= current.files:
        raise RuntimeError("Managed document revision changed")
