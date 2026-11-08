"""Cross-platform single-instance lock for `agnes push`.

Wraps :class:`filelock.FileLock` (which delegates to ``fcntl.flock`` on POSIX
and ``msvcrt.locking`` on Windows) into a context manager that returns
``None`` when another push is already running. Callers use it via:

.. code-block:: python

    with acquire_or_skip(workspace) as lock:
        if lock is None:
            return  # silent exit — another push holds the lock
        do_push()

The OS releases the lock automatically when the holding process exits
(including crashes), so we do NOT track PIDs or stale-lock ages. The lock
file persists between runs but stays empty — :class:`filelock` only uses
it for the kernel-level lock handle.
"""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from filelock import FileLock, Timeout


_LOCK_FILENAME = "agnes-push.lock"


def lock_path(workspace: Path) -> Path:
    """Resolve ``<workspace>/.claude/agnes-push.lock``."""
    claude_dir = workspace / ".claude"
    claude_dir.mkdir(parents=True, exist_ok=True)
    return claude_dir / _LOCK_FILENAME


@contextmanager
def acquire_path_or_skip(lock_file: Path, wait_s: float = 0) -> Iterator[FileLock | None]:
    try:
        lock_file.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        yield None
        return
    lock = FileLock(str(lock_file))
    try:
        lock.acquire(timeout=wait_s)
    except (Timeout, OSError):
        yield None
        return
    try:
        yield lock
    finally:
        lock.release()


@contextmanager
def acquire_or_skip(workspace: Path, wait_s: float = 0) -> Iterator[FileLock | None]:
    with acquire_path_or_skip(lock_path(workspace), wait_s) as lock:
        yield lock
