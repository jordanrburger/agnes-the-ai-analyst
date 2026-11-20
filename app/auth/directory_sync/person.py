from __future__ import annotations

import dataclasses
import logging
import threading
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor, wait
from datetime import datetime

from app.auth.directory_sync import permission, sweep
from app.auth.group_sources.types import Groups
from src.directory.sync import ListedUser, ListingError, people_wanted

logger = logging.getLogger(__name__)

MAX_PENDING = 500
WRITE_FAILED = "write_failed"
READ_FAILED = "read_failed"

_lock = threading.Lock()
_executor: ThreadPoolExecutor | None = None
_pending: set[Future] = set()
_dropping = False
_closed = False


def known(result: Groups) -> ListedUser | None:
    if result.person_error is not None:
        raise result.person_error
    return result.person


def hand_over(
    provider: str,
    read: Callable[[], ListedUser | None],
    *,
    proves_permission: bool = True,
    read_at: datetime | None = None,
) -> bool:
    global _executor, _dropping
    with _lock:
        if _closed:
            return False
        if len(_pending) >= MAX_PENDING:
            if not _dropping:
                _dropping = True
                logger.info("%s: the directory write queue is full; profiles are dropped until it drains", provider)
            return False
        _dropping = False
        if _executor is None:
            _executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="directory-person")
        try:
            future = _executor.submit(_run, provider, read, proves_permission, read_at)
        except RuntimeError:
            return False
        _pending.add(future)
    future.add_done_callback(_done)
    return True


def flush(timeout: float = 10.0) -> bool:
    with _lock:
        pending = list(_pending)
    return not wait(pending, timeout=timeout).not_done


def shutdown() -> None:
    global _executor, _closed
    with _lock:
        _closed = True
        executor, _executor = _executor, None
        _pending.clear()
    if executor is not None:
        executor.shutdown(wait=False, cancel_futures=True)


def _done(future: Future) -> None:
    with _lock:
        _pending.discard(future)


def _run(
    provider: str, read: Callable[[], ListedUser | None], proves_permission: bool, read_at: datetime | None
) -> None:
    try:
        _write(provider, read, proves_permission, read_at)
    except Exception:
        logger.warning("%s: writing a profile to the directory failed", provider, exc_info=True)


def _db_now() -> datetime:
    from src.repositories import group_sync_state_repo

    return group_sync_state_repo().db_now()


def _write(
    provider: str, read: Callable[[], ListedUser | None], proves_permission: bool, read_at: datetime | None
) -> None:
    if not people_wanted(provider):
        return
    since = read_at if read_at is not None else _db_now()
    try:
        listed = read()
    except ListingError as error:
        permission.note_person_read_error(provider, error)
        return
    except Exception:
        logger.debug("%s: reading one profile failed", provider, exc_info=True)
        permission.note_person_error(provider, READ_FAILED)
        return
    if listed is None or not people_wanted(provider):
        return
    try:
        sweep.write_one(provider, dataclasses.replace(listed, present=listed.present - {"status"}), read_at=since)
    except Exception:
        logger.warning("%s: saving one profile to the directory failed", provider, exc_info=True)
        permission.note_person_error(provider, WRITE_FAILED)
        return
    permission.note_person_read_ok(provider, proves_permission=proves_permission)


def _reset_for_tests() -> None:
    global _executor, _dropping, _closed
    with _lock:
        executor, _executor = _executor, None
        _pending.clear()
        _dropping = False
        _closed = False
    if executor is not None:
        executor.shutdown(wait=True, cancel_futures=True)
