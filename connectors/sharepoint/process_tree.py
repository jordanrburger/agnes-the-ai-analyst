from __future__ import annotations

import os
import signal
from typing import Any


def become_group_leader() -> None:
    try:
        os.setsid()
    except OSError:
        pass


def _rss_bytes(pid: int) -> int | None:
    try:
        with open(f"/proc/{pid}/status") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        return None
    return None


def _process_table() -> list[tuple[int, int, int]]:
    try:
        entries = os.listdir("/proc")
    except OSError:
        return []
    table: list[tuple[int, int, int]] = []
    for entry in entries:
        if not entry.isdigit():
            continue
        try:
            with open(f"/proc/{entry}/stat") as f:
                stat = f.read()
            fields = stat[stat.rindex(")") + 2 :].split()
            table.append((int(entry), int(fields[1]), int(fields[2])))
        except (OSError, ValueError, IndexError):
            continue
    return table


def _members(leader: int) -> set[int]:
    table = _process_table()
    children: dict[int, list[int]] = {}
    for pid, ppid, _pgrp in table:
        children.setdefault(ppid, []).append(pid)
    members = {pid for pid, _ppid, pgrp in table if pgrp == leader}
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
    table = _process_table()
    leader_gone = all(member != pid for member, _ppid, _pgrp in table)
    if leader_gone and any(pgrp == pid for _pid, _ppid, pgrp in table):
        try:
            os.killpg(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
