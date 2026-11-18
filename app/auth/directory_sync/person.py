from __future__ import annotations

import dataclasses
import logging
import threading
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor, wait

from app.auth.directory_sync import permission, sweep
from app.auth.group_sources.types import Groups
from src.directory.sync import ListedUser, ListingError, people_wanted

logger = logging.getLogger(__name__)

MAX_PENDING = 500

_lock = threading.Lock()
_executor: ThreadPoolExecutor | None = None
_pending: set[Future] = set()


def known(result: Groups) -> ListedUser | None:
    if result.person_error is not None:
        raise result.person_error
    return result.person


def hand_over(provider: str, read: Callable[[], ListedUser | None], *, proves_permission: bool = True) -> bool:
    global _executor
    with _lock:
        if len(_pending) >= MAX_PENDING:
            logger.debug("%s: the directory write queue is full; this profile is dropped", provider)
            return False
        if _executor is None:
            _executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="directory-person")
        try:
            future = _executor.submit(_run, provider, read, proves_permission)
        except RuntimeError:
            return False
        _pending.add(future)
    future.add_done_callback(_done)
    return True


def flush(timeout: float = 10.0) -> bool:
    with _lock:
        pending = list(_pending)
    return not wait(pending, timeout=timeout).not_done


def _done(future: Future) -> None:
    with _lock:
        _pending.discard(future)


def _run(provider: str, read: Callable[[], ListedUser | None], proves_permission: bool) -> None:
    try:
        _write(provider, read, proves_permission)
    except Exception:
        logger.warning("%s: writing a profile to the directory failed", provider, exc_info=True)


def _write(provider: str, read: Callable[[], ListedUser | None], proves_permission: bool) -> None:
    if not people_wanted(provider):
        return
    try:
        listed = read()
    except ListingError as error:
        permission.note_person_read_error(provider, error)
        return
    except Exception:
        logger.debug("%s: reading one profile failed", provider, exc_info=True)
        permission.note_person_error(provider, "error")
        return
    if listed is None or not people_wanted(provider):
        return
    try:
        sweep.write_one(provider, dataclasses.replace(listed, present=listed.present - {"status"}))
    except Exception:
        logger.debug("%s: writing one profile to the directory failed", provider, exc_info=True)
        permission.note_person_error(provider, "error")
        return
    permission.note_person_read_ok(provider, proves_permission=proves_permission)


def _reset_for_tests() -> None:
    global _executor
    with _lock:
        executor, _executor = _executor, None
        _pending.clear()
    if executor is not None:
        executor.shutdown(wait=True, cancel_futures=True)
