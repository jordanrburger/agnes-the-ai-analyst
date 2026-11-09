from __future__ import annotations

import logging
import os
import signal
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

logger = logging.getLogger(__name__)

_PF_EXITING = 0x4
_IDLE_OOM_SCORE_ADJ = 500
_ACTIVE_OOM_SCORE_ADJ = 1000

_oom_score_adj_fd: int | None = None


def isolate_conversion_process() -> None:
    global _oom_score_adj_fd
    try:
        os.setsid()
    except OSError:
        pass
    try:
        _oom_score_adj_fd = os.open("/proc/self/oom_score_adj", os.O_WRONLY)
    except OSError:
        _oom_score_adj_fd = None
    _write_oom_score_adj(_IDLE_OOM_SCORE_ADJ)


def _write_oom_score_adj(value: int) -> None:
    if _oom_score_adj_fd is None:
        return
    try:
        os.pwrite(_oom_score_adj_fd, str(value).encode(), 0)
    except OSError:
        pass


@contextmanager
def converting() -> Iterator[None]:
    _write_oom_score_adj(_ACTIVE_OOM_SCORE_ADJ)
    try:
        yield
    finally:
        _write_oom_score_adj(_IDLE_OOM_SCORE_ADJ)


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


def kill_own_group_leftovers() -> None:
    me = os.getpid()
    for pid, _ppid, pgrp, _name in _process_table():
        if pgrp == me and pid != me:
            try:
                os.kill(pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass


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
