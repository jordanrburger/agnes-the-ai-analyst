from __future__ import annotations

import os
import threading
from contextlib import ContextDecorator


class _ForkSafeLock(ContextDecorator):
    def __init__(self) -> None:
        self._reset()
        os.register_at_fork(after_in_child=self._reset)

    def _reset(self) -> None:
        self._lock = threading.RLock()

    def __enter__(self) -> _ForkSafeLock:
        self._lock.acquire()
        return self

    def __exit__(self, *exc: object) -> None:
        self._lock.release()


PDFIUM_LOCK = _ForkSafeLock()
