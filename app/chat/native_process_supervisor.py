from __future__ import annotations

import ctypes
import os
import signal
import subprocess
import sys
import time
from pathlib import Path


def _linux_children() -> list[int]:
    path = Path(f"/proc/self/task/{os.getpid()}/children")
    return [int(pid) for pid in path.read_text().split()]


def _group_has_children() -> bool:
    process = subprocess.Popen(["/bin/ps", "-axo", "pid=,pgid=,stat="], stdout=subprocess.PIPE, text=True)
    output, _ = process.communicate()
    if process.returncode:
        raise RuntimeError("The native command process group could not be inspected")
    for line in output.splitlines():
        pid, pgid, status = line.split(maxsplit=2)
        if int(pgid) == os.getpgrp() and int(pid) not in (os.getpid(), process.pid) and not status.startswith("Z"):
            return True
    return False


def supervise(command: list[str]) -> int:
    if not command or os.getpgrp() != os.getpid():
        raise RuntimeError("Native command supervision requires its own process group")
    linux = sys.platform == "linux"
    if linux:
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.prctl(36, 1, 0, 0, 0):
            raise OSError(ctypes.get_errno(), "Native command child ownership could not be enabled")
    elif sys.platform != "darwin":
        raise RuntimeError("Native command supervision is unsupported on this platform")
    stopping = False

    def request_stop(_signum, _frame):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    process = subprocess.Popen(command)
    result = 0
    while True:
        if stopping:
            if not linux:
                os.killpg(os.getpgrp(), signal.SIGKILL)
            for pid in _linux_children():
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
        live_children = True
        while True:
            try:
                pid, status = os.waitpid(-1, os.WNOHANG)
            except ChildProcessError:
                live_children = False
                break
            if pid == 0:
                break
            if pid == process.pid:
                result = os.waitstatus_to_exitcode(status)
                process.returncode = result
        if not live_children and (linux or not _group_has_children()):
            return result if result >= 0 else 128 - result
        time.sleep(0.01)


if __name__ == "__main__":
    raise SystemExit(supervise(sys.argv[1:]))
