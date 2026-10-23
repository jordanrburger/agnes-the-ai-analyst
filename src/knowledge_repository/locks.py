from __future__ import annotations

import hashlib
import threading
import time
from typing import Any

_guard = threading.Lock()
_locks: dict[str, threading.Lock] = {}
_POLL_SECONDS = 0.1
_NO_DATABASE = object()


def advisory_key(user_id: str) -> int:
    digest = hashlib.sha256(f"knowledge_repository:{user_id}".encode()).digest()
    return int.from_bytes(digest[:8], "big", signed=True)


def _local(user_id: str) -> threading.Lock:
    with _guard:
        return _locks.setdefault(user_id, threading.Lock())


def _hold(user_id: str) -> Any:
    from src.repositories import RequiresPostgresBackend, knowledge_repository_leases_repo

    try:
        leases = knowledge_repository_leases_repo()
    except RequiresPostgresBackend:
        return _NO_DATABASE
    return leases.try_hold(user_id)


def _let_go(user_id: str, held: Any) -> None:
    if held is _NO_DATABASE:
        return
    from src.repositories import knowledge_repository_leases_repo

    knowledge_repository_leases_repo().let_go(user_id, held)


class RepositoryWriteLock:
    def __init__(self, user_id: str) -> None:
        self.user_id = user_id
        self._local = _local(user_id)
        self._held: Any = None

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        deadline = time.monotonic() + timeout if blocking and timeout >= 0 else None
        if not self._local.acquire(blocking, timeout if blocking else -1):
            return False
        try:
            while True:
                held = _hold(self.user_id)
                if held is not None:
                    self._held = held
                    return True
                if not blocking or (deadline is not None and time.monotonic() >= deadline):
                    self._local.release()
                    return False
                time.sleep(_POLL_SECONDS)
        except BaseException:
            self._local.release()
            raise

    def release(self) -> None:
        held, self._held = self._held, None
        try:
            _let_go(self.user_id, held)
        finally:
            self._local.release()


def writer_lock(user_id: str) -> RepositoryWriteLock:
    return RepositoryWriteLock(user_id)
