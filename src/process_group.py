from __future__ import annotations

import os
import signal
import subprocess
import sys

_WINDOWS_NEW_PROCESS_GROUP = 0x00000200


def _is_windows() -> bool:
    return sys.platform == "win32"


def popen_group_kwargs() -> dict:
    if _is_windows():
        return {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", _WINDOWS_NEW_PROCESS_GROUP)}
    return {"start_new_session": True}


def terminate_group(proc: subprocess.Popen) -> None:
    if _is_windows():
        try:
            os.kill(proc.pid, getattr(signal, "CTRL_BREAK_EVENT", 1))
        except OSError:
            pass
        try:
            subprocess.run(["taskkill", "/T", "/PID", str(proc.pid)], capture_output=True, check=False, timeout=10)
        except (OSError, subprocess.SubprocessError):
            pass
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except (OSError, ProcessLookupError):
        pass


def kill_group(proc: subprocess.Popen) -> None:
    if _is_windows():
        try:
            subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                capture_output=True,
                check=False,
                timeout=10,
            )
        except (OSError, subprocess.SubprocessError):
            pass
        try:
            proc.kill()
        except OSError:
            pass
        return
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, ProcessLookupError):
        pass
