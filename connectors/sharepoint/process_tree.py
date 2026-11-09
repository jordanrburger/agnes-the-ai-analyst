from __future__ import annotations

import ctypes
import logging
import os
import signal
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

logger = logging.getLogger(__name__)

_PF_EXITING = 0x4
_PR_SET_DUMPABLE = 4
_IDLE_OOM_SCORE_ADJ = 500
_ACTIVE_OOM_SCORE_ADJ = 1000
_LEFTOVER_EXIT_WAIT_S = 2.0
_LEFTOVER_EXIT_POLL_S = 0.02


def isolate_conversion_process() -> None:
    try:
        os.setsid()
    except OSError:
        pass
    _write_oom_score_adj(_IDLE_OOM_SCORE_ADJ)


def _write_oom_score_adj(value: int) -> None:
    try:
        with open("/proc/self/oom_score_adj", "w") as f:
            f.write(str(value))
    except OSError:
        pass


def _set_dumpable(flag: int) -> None:
    if not sys.platform.startswith("linux"):
        return
    try:
        ctypes.CDLL(None, use_errno=True).prctl(_PR_SET_DUMPABLE, flag, 0, 0, 0)
    except (OSError, AttributeError):
        pass


def _set_oom_score_adj_while_undumpable(value: int) -> None:
    _set_dumpable(1)
    try:
        _write_oom_score_adj(value)
    finally:
        _set_dumpable(0)


@contextmanager
def converting() -> Iterator[None]:
    _set_oom_score_adj_while_undumpable(_ACTIVE_OOM_SCORE_ADJ)
    try:
        yield
    finally:
        kill_own_group_leftovers()
        _set_oom_score_adj_while_undumpable(_IDLE_OOM_SCORE_ADJ)


def _rss_bytes(pid: int) -> int | None:
    try:
        with open(f"/proc/{pid}/status") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        return None
    return None


def _process_table() -> list[tuple[int, int, int, str]]:
    try:
        entries = os.listdir("/proc")
    except OSError:
        return []
    table: list[tuple[int, int, int, str]] = []
    for entry in entries:
        if not entry.isdigit():
            continue
        try:
            with open(f"/proc/{entry}/stat") as f:
                stat = f.read()
            fields = stat[stat.rindex(")") + 2 :].split()
            if fields[0] in ("Z", "X") or int(fields[6]) & _PF_EXITING:
                continue
            table.append((int(entry), int(fields[1]), int(fields[2]), stat[stat.find("(") + 1 : stat.rindex(")")]))
        except (OSError, ValueError, IndexError):
            continue
    return table


def _own_group_leftovers() -> list[int]:
    me = os.getpid()
    return [pid for pid, _ppid, pgrp, _name in _process_table() if pgrp == me and pid != me]


def kill_own_group_leftovers() -> None:
    leftovers = _own_group_leftovers()
    for pid in leftovers:
        try:
            os.kill(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    deadline = time.monotonic() + _LEFTOVER_EXIT_WAIT_S
    while leftovers and _own_group_leftovers() and time.monotonic() < deadline:
        time.sleep(_LEFTOVER_EXIT_POLL_S)


def _members(leader: int) -> set[int]:
    table = _process_table()
    children: dict[int, list[int]] = {}
    for pid, ppid, _pgrp, _name in table:
        children.setdefault(ppid, []).append(pid)
    members = {pid for pid, _ppid, pgrp, _name in table if pgrp == leader}
    pending = [leader, *members]
    while pending:
        for child in children.get(pending.pop(), ()):
            if child not in members:
                members.add(child)
                pending.append(child)
    members.discard(leader)
    return members


def group_rss_bytes(leader: int) -> int | None:
    own = _rss_bytes(leader)
    if own is None:
        return None
    return own + sum(_rss_bytes(pid) or 0 for pid in _members(leader))


def _signal_group(proc: Any, sig: int) -> None:
    pid = getattr(proc, "pid", None)
    if pid:
        try:
            os.killpg(pid, sig)
        except (ProcessLookupError, PermissionError):
            pass


def terminate_group(proc: Any) -> None:
    _signal_group(proc, signal.SIGTERM)
    proc.terminate()


def kill_group(proc: Any) -> None:
    _signal_group(proc, signal.SIGKILL)
    proc.kill()


def kill_leftover_group(proc: Any) -> None:
    pid = getattr(proc, "pid", None)
    if not pid:
        return
    if os.path.exists(f"/proc/{pid}"):
        return
    table = _process_table()
    leftovers = sorted(name for _member, _ppid, pgrp, name in table if pgrp == pid)
    if not leftovers:
        return
    try:
        os.killpg(pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        return
    logger.warning(
        "sharepoint crawl: killed %d process(es) a conversion worker left behind in its group %d: %s",
        len(leftovers),
        pid,
        ", ".join(leftovers),
    )
