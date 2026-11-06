from __future__ import annotations

import os
import sys
import threading
import time
from collections.abc import Callable

_INTERVAL_S = 2.0


def start() -> None:
    threading.Thread(target=_run, args=(os.getppid(),), name="agnes-mcp-parent-watchdog", daemon=True).start()


def _run(parent: int) -> None:
    gone = _windows_check() if sys.platform == "win32" else _posix_check(parent)
    if gone is None:
        return
    while not gone():
        time.sleep(_INTERVAL_S)
    _end()


def _posix_check(parent: int) -> Callable[[], bool] | None:
    if parent <= 1:
        return None
    return lambda: os.getppid() != parent


def _windows_check() -> Callable[[], bool] | None:
    from cli.commands import _win_deferred_update as procs

    table = procs._process_table(ancestors_of=os.getpid())
    me = table.get(os.getpid())
    host = procs._session_host(table, me) if me is not None else None
    return procs._exit_watch(host) if host is not None else None


def _end() -> None:
    try:
        print("[agnes mcp] the session that started this server is gone; exiting", file=sys.stderr, flush=True)
    except (OSError, ValueError):
        pass
    os._exit(0)
