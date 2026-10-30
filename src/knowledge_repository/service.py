from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from src.knowledge_repository import paths as kr_paths
from src.knowledge_repository import settings, storage
from src.knowledge_repository.locks import writer_lock
from src.knowledge_repository.reader import RepositoryReader

REMOVAL_MESSAGE = "Remove Local-Only Paths from the hosted repository"
ERASE_CAPTURE_WAIT_S = 120.0


class RepositoryRefusal(Exception):
    def __init__(self, code: str, status: int, message: str) -> None:
        super().__init__(code)
        self.code = code
        self.status = status
        self.message = message


@dataclass(frozen=True)
class LocalOnlyChange:
    local_only_paths: list[str]
    removed_from_head: list[str]


def _repo() -> Any:
    from src.repositories import knowledge_repositories_repo

    return knowledge_repositories_repo()


def _index_repo() -> Any:
    from src.repositories import knowledge_repository_index_repo

    return knowledge_repository_index_repo()


def own(user_id: str) -> dict[str, Any] | None:
    return _repo().get(reader=RepositoryReader.owner(user_id))


def create(user_id: str) -> dict[str, Any]:
    if not settings.in_rollout_audience(user_id):
        raise RepositoryRefusal(
            "knowledge_repository_not_available",
            403,
            "Personal Knowledge Repositories are not offered to you on this instance yet",
        )
    defaults = kr_paths.valid_entries(settings.setting("default_local_only_paths"))
    if not _repo().create(user_id, defaults):
        raise RepositoryRefusal("knowledge_repository_exists", 409, "You already have a Personal Knowledge Repository")
    try:
        storage.init(user_id)
    except Exception:
        _repo().delete(user_id)
        raise
    return own(user_id) or {}


@contextmanager
def _capture_paused(user_id: str) -> Iterator[None]:
    from src.repositories import RequiresPostgresBackend, memory_signals_repo

    try:
        signals = memory_signals_repo()
    except RequiresPostgresBackend:
        yield
        return
    with signals.try_personal_routing_lock(user_id, timeout_s=ERASE_CAPTURE_WAIT_S) as held:
        if not held:
            raise RepositoryRefusal(
                "repository_busy", 409, "Your repository's pages are being read into your notes; try again"
            )
        yield


def erase_knowledge_repository(user_id: str) -> dict[str, Any]:
    from src.knowledge_repository import capture
    from src.repositories import RequiresPostgresBackend, memory_items_repo

    lock = writer_lock(user_id)
    if not lock.acquire(timeout=120):
        raise RepositoryRefusal("repository_busy", 409, "A push to this repository is running; try again")
    try:
        with _capture_paused(user_id):
            size = storage.size_bytes(user_id) if storage.exists(user_id) else 0
            staged = storage.stage_erase(user_id)
            try:
                with memory_items_repo().transaction() as conn:
                    capture.erase_notes(user_id, conn=conn)
                    row_deleted = _repo().delete(user_id, conn=conn)
                    _index_repo().clear(user_id, conn=conn)
            except RequiresPostgresBackend:
                row_deleted = False
            except Exception:
                if staged is not None:
                    storage.restore(user_id, staged)
                raise
            try:
                purged = storage.purge_erased(user_id)
            except OSError as exc:
                raise RepositoryRefusal(
                    "knowledge_repository_erase_failed",
                    500,
                    "The repository could not be removed from disk; try again",
                ) from exc
    finally:
        lock.release()
    return {"erased": bool(row_deleted or staged is not None or purged), "size_bytes": size}


def record_push(user_id: str, expected_head: str | None) -> dict[str, Any]:
    head = storage.head(user_id)
    size = storage.size_bytes(user_id)
    landed = head is not None and head == expected_head
    if landed:
        _repo().record_push(user_id, head_sha=head, size_bytes=size)
        head_moved(user_id)
    return {"head_sha": head, "size_bytes": size, "landed": landed}


def set_local_only_paths(user_id: str, requested: list[object]) -> LocalOnlyChange:
    try:
        entries = kr_paths.normalize_entries(requested)
    except kr_paths.InvalidLocalOnlyPath as exc:
        raise RepositoryRefusal("invalid_local_only_path", 422, str(exc)) from exc
    if len(entries) > settings.MAX_LOCAL_ONLY_PATHS:
        raise RepositoryRefusal(
            "too_many_local_only_paths", 422, f"Keep at most {settings.MAX_LOCAL_ONLY_PATHS} Local-Only Paths"
        )
    if own(user_id) is None:
        raise RepositoryRefusal("knowledge_repository_not_found", 404, "You have no Personal Knowledge Repository")
    lock = writer_lock(user_id)
    if not lock.acquire(timeout=30):
        raise RepositoryRefusal("repository_busy", 409, "A push to your repository is running; try again")
    try:
        _repo().set_local_only_paths(
            user_id, entries, head_sha=storage.head(user_id), size_bytes=storage.size_bytes(user_id)
        )
        removed = storage.remove_from_head(
            user_id, lambda path: kr_paths.is_local_only(path, entries), REMOVAL_MESSAGE
        )
        _repo().set_local_only_paths(
            user_id, entries, head_sha=storage.head(user_id), size_bytes=storage.size_bytes(user_id)
        )
    except RuntimeError as exc:
        raise RepositoryRefusal("repository_busy", 409, "Your repository changed meanwhile; try again") from exc
    finally:
        lock.release()
    if removed:
        head_moved(user_id)
    return LocalOnlyChange(local_only_paths=entries, removed_from_head=removed)


def head_moved(user_id: str) -> None:
    from src.knowledge_repository import indexer

    indexer.enqueue(user_id)
