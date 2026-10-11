import signal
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


def test_windows_signals_the_group_then_kills_the_tree_then_the_parent(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.delattr(pg.os, "killpg", raising=False)
    events = []
    monkeypatch.setattr(pg.os, "kill", lambda pid, sig: events.append(("group_signal", pid, sig)))
    monkeypatch.setattr(pg.subprocess, "run", lambda argv, **kw: events.append(("taskkill", *argv[1:])))

    class _Tracked(_Proc):
        def terminate(self):
            events.append(("terminate",))

        def kill(self):
            events.append(("parent_kill",))

    proc = _Tracked()
    pg.terminate_group(proc)
    pg.kill_group(proc)
    assert [e[0] for e in events] == ["group_signal", "taskkill", "taskkill", "parent_kill"]
    assert events[0][1] == 4242
    assert events[1] == ("taskkill", "/T", "/PID", "4242")
    assert events[2] == ("taskkill", "/T", "/F", "/PID", "4242")


def test_windows_kill_survives_a_missing_taskkill(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")

    def boom(*a, **k):
        raise FileNotFoundError("taskkill")

    monkeypatch.setattr(pg.subprocess, "run", boom)
    proc = _Proc()
    pg.kill_group(proc)
    assert proc.calls == ["kill"]
