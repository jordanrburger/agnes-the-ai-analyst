import signal
import subprocess
import sys

from src import process_group as pg


class _Proc:
    pid = 4242

    def __init__(self):
        self.calls = []

    def terminate(self):
        self.calls.append("terminate")

    def kill(self):
        self.calls.append("kill")


def test_posix_starts_a_new_session(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    assert pg.popen_group_kwargs() == {"start_new_session": True}


def test_windows_starts_a_new_process_group(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    kwargs = pg.popen_group_kwargs()
    assert kwargs == {"creationflags": 0x00000200}
    assert "start_new_session" not in kwargs


def test_posix_signals_the_process_group(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    sent = []
    monkeypatch.setattr(pg.os, "killpg", lambda pid, sig: sent.append((pid, sig)), raising=False)
    proc = _Proc()
    pg.terminate_group(proc)
    pg.kill_group(proc)
    assert sent == [(4242, signal.SIGTERM), (4242, signal.SIGKILL)]
    assert proc.calls == []


def test_windows_never_touches_killpg(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.delattr(pg.os, "killpg", raising=False)
    ran = []
    monkeypatch.setattr(pg.subprocess, "run", lambda argv, **kw: ran.append(argv))
    proc = _Proc()
    pg.terminate_group(proc)
    pg.kill_group(proc)
    assert ran == [["taskkill", "/T", "/F", "/PID", "4242"]]
    assert proc.calls == ["terminate", "kill"]


def test_windows_kill_survives_a_missing_taskkill(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")

    def boom(*a, **k):
        raise FileNotFoundError("taskkill")

    monkeypatch.setattr(pg.subprocess, "run", boom)
    proc = _Proc()
    pg.kill_group(proc)
    assert proc.calls == ["kill"]


def test_group_helpers_stop_a_real_child_on_this_host():
    if sys.platform == "win32":
        return
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], **pg.popen_group_kwargs())
    pg.kill_group(proc)
    assert proc.wait(timeout=10) != 0
