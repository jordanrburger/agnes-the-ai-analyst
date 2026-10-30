from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

from src.corporate_memory.scope import KIND_AGENT, KIND_AGENT_USER, KIND_USER, MemoryReader, Scope

ORGANISATION_REVIEW = "organisation-review"
ORGANISATION_CAPTURE = "organisation-capture"
PERSONAL_REPO = "personal_repo"
PRIVATE_SOURCE_NOTE = "private_source_note"
REPOSITORY_DERIVED_NOTE = "repository_derived_note"
REPOSITORY_NOTE_NOT_SHARED = "repository_note_not_shared"
MEMORY_NOT_SHAREABLE = "memory_not_shareable"

Move = Literal["share", "unshare"]

_ISSUER = object()


class ScopeMoveRefused(Exception):
    def __init__(self, status: int, code: str) -> None:
        super().__init__(code)
        self.status = status
        self.code = code


@dataclass(frozen=True)
class ScopeMovePermit:
    note_id: str
    source: str
    target: str
    issuer: object = field(repr=False, compare=False)
    actor_user_id: str | None = None

    def __post_init__(self) -> None:
        if self.issuer is not _ISSUER:
            raise TypeError("a scope move permit is issued only by scope_moves")


def _scope(value: object) -> Scope | None:
    try:
        return Scope.parse(str(value or ""))
    except ValueError:
        return None


def rescope_target(note: Mapping[str, Any]) -> str | None:
    scope = _scope(note.get("scope"))
    if scope is None:
        return None
    if scope.kind == KIND_AGENT_USER:
        return str(Scope(KIND_AGENT, agent_id=scope.agent_id))
    if scope.kind == KIND_AGENT:
        writer = note.get("written_by_user_id") or note.get("owner_user_id")
        return str(Scope(KIND_AGENT_USER, agent_id=scope.agent_id, user_id=str(writer))) if writer else None
    return None


def _repository_owner(note: Mapping[str, Any]) -> str | None:
    scope = _scope(note.get("scope"))
    if scope is not None and scope.kind == KIND_USER:
        return scope.user_id
    owner = note.get("owner_user_id")
    return str(owner) if owner else None


def _source_page(note: Mapping[str, Any]) -> tuple[str, str] | None:
    ref = note.get("source_ref")
    path = ref.get("path") if isinstance(ref, Mapping) else None
    owner = _repository_owner(note)
    return (owner, str(path)) if path and owner else None


def live_private(note: Mapping[str, Any]) -> bool:
    if note.get("source_kind") != PERSONAL_REPO:
        return False
    page = _source_page(note)
    if page is None:
        return True
    from sqlalchemy.exc import SQLAlchemyError

    from src.knowledge_repository.reader import RepositoryReader
    from src.repositories import RequiresPostgresBackend, knowledge_repository_index_repo

    try:
        visibility = knowledge_repository_index_repo().visibility(
            reader=RepositoryReader.privacy(page[0]), path=page[1]
        )
    except (RequiresPostgresBackend, SQLAlchemyError):
        return True
    return visibility != "normal"


def live_shared(note: Mapping[str, Any]) -> bool:
    page = _source_page(note)
    if page is None:
        return False
    from sqlalchemy.exc import SQLAlchemyError

    from src.knowledge_repository.reader import RepositoryReader
    from src.repositories import RequiresPostgresBackend, knowledge_repository_index_repo

    try:
        return bool(
            knowledge_repository_index_repo().declares_organisation(
                reader=RepositoryReader.privacy(page[0]), path=page[1]
            )
        )
    except (RequiresPostgresBackend, SQLAlchemyError):
        return False


def refuse_leaving(
    note: Mapping[str, Any],
    target: str,
    *,
    private_now: Callable[[Mapping[str, Any]], bool] = live_private,
    shared_now: Callable[[Mapping[str, Any]], bool] = live_shared,
) -> None:
    if target == str(note.get("scope") or ""):
        return
    if note.get("source_kind") == PERSONAL_REPO and target != ORGANISATION_REVIEW:
        raise ScopeMoveRefused(422, REPOSITORY_DERIVED_NOTE)
    if note.get("private_source_at") is not None or private_now(note):
        raise ScopeMoveRefused(422, PRIVATE_SOURCE_NOTE)
    if note.get("source_kind") == PERSONAL_REPO and not shared_now(note):
        raise ScopeMoveRefused(422, REPOSITORY_NOTE_NOT_SHARED)


def move(note_id: str, action: Move, *, reader: MemoryReader) -> dict[str, Any] | None:
    from src.repositories import memory_notes_repo

    repo = memory_notes_repo()
    note = repo.get(note_id, reader=reader)
    if note is None:
        return None
    scope = _scope(note.get("scope"))
    if scope is None or scope.kind not in (KIND_AGENT, KIND_AGENT_USER):
        raise ScopeMoveRefused(409, MEMORY_NOT_SHAREABLE)
    if scope.kind == (KIND_AGENT if action == "share" else KIND_AGENT_USER):
        return note
    target = rescope_target(note)
    if target is None:
        raise ScopeMoveRefused(409, MEMORY_NOT_SHAREABLE)
    if action == "share":
        refuse_leaving(note, target)
    permit = ScopeMovePermit(note_id=note_id, source=str(scope), target=target, issuer=_ISSUER)
    repo.rescope(note_id, permit=permit, reader=reader)
    return repo.get(note_id, reader=reader)


def promote(
    note_id: str, statement: str, *, actor_user_id: str, writes_per_hour: int, reader: MemoryReader
) -> dict[str, Any] | None:
    from src.corporate_memory import promotion
    from src.repositories import memory_notes_repo

    note = memory_notes_repo().get(note_id, reader=reader)
    if note is None:
        return None
    promotion.check_promotable(note, actor_user_id)
    refuse_leaving(note, ORGANISATION_REVIEW)
    permit = ScopeMovePermit(
        note_id=note_id,
        source=str(note["scope"]),
        target=ORGANISATION_REVIEW,
        issuer=_ISSUER,
        actor_user_id=actor_user_id,
    )
    return promotion.submit(permit, note, statement, actor_user_id=actor_user_id, writes_per_hour=writes_per_hour)


def withdraw(note_id: str, *, reader: MemoryReader) -> bool:
    from src.corporate_memory import promotion
    from src.repositories import memory_notes_repo

    note = memory_notes_repo().get(note_id, reader=reader)
    if note is None:
        return False
    promotion.withdraw(note, reader=reader)
    return True
